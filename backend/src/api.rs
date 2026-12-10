use axum::{
    Json, Router,
    extract::{
        DefaultBodyLimit, Path, Query, State,
        rejection::{JsonRejection, PathRejection, QueryRejection},
    },
    http::StatusCode,
    routing::{get, post},
};

use crate::{
    analysis::{
        self, AnalysisRequest, AnalysisResponse, NetworkMatch, NetworkOption, NetworkQuery,
        NetworkRollout,
    },
    config::state::AppState,
    interpretation_client::InterpretationError,
    models::{automaton::AutomatonDefinition, simulation::validate_automaton_limits},
    models::{
        interpretation::{InterpretationRequest, InterpretationResponse},
        simulation::{
            ErrorResponse, SimulationGeneration, SimulationListQuery, SimulationListResponse,
            SimulationPreparationRequest, SimulationRequest, SimulationResponse,
            SimulationStepRequest, SimulationValidationResponse, StoredSimulation,
        },
    },
    networks::{self, CatalogEntry, NetworkKind, Signature},
    rule_table, simulation_store, simulator, world_initializer,
};
use serde::Deserialize;
use serde_json::Value;

const MAX_REQUEST_BODY_BYTES: usize = 256 * 1024;

pub fn router() -> Router<AppState> {
    Router::new()
        .route("/automata/interpret", post(interpret_automaton))
        .route("/simulations", get(list_simulations))
        .route("/simulations/prepare", post(prepare_simulation))
        .route("/simulations/validate", post(validate_simulation))
        .route("/simulations/run", post(run_simulation))
        .route("/simulations/examples/{name}", get(get_example))
        .route(
            "/simulations/{id}",
            get(get_simulation).delete(delete_simulation),
        )
        .route("/simulations/{id}/step", post(step_simulation))
        .route("/simulations/{id}/analyze", post(analyze_simulation))
        .route("/simulations/{id}/network", get(network_rollout))
        .route("/networks", get(list_networks))
        .route("/networks/match", post(match_network))
        .route("/networks/train", post(train_network))
        .route(
            "/networks/jobs/{id}",
            get(training_job).delete(cancel_training),
        )
        .route("/networks/{id}", axum::routing::delete(delete_network))
        .route(
            "/simulations/{id}/generations/{generation}",
            get(get_generation),
        )
        .layer(DefaultBodyLimit::max(MAX_REQUEST_BODY_BYTES))
}

async fn analyze_simulation(
    State(state): State<AppState>,
    path: Result<Path<i64>, PathRejection>,
    payload: Result<Json<AnalysisRequest>, JsonRejection>,
) -> Result<Json<AnalysisResponse>, (StatusCode, Json<ErrorResponse>)> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let Json(query) = payload.map_err(|error| error_response(error.status(), error.body_text()))?;
    let stored = simulation_store::get_step(&state.db, id)
        .await
        .map_err(storage_error)?
        .ok_or_else(|| error_response(StatusCode::NOT_FOUND, "Simulation not found".into()))?;
    let prediction_input = query.compare_prediction.then(|| {
        (
            stored.request.automaton.clone(),
            stored.request.initial_world.clone(),
            query.generation,
        )
    });
    let mut result =
        tokio::task::spawn_blocking(move || analysis::analyze(&stored.request, &query))
            .await
            .map_err(|_| {
                error_response(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "Analysis worker could not complete".into(),
                )
            })?
            .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    if let Some((automaton, world, steps)) = prediction_input {
        if steps > 50 {
            result.prediction_error = Some("Comparația NN acceptă cel mult 50 de pași.".into());
        } else {
            match state.interpreter.predict(&automaton, &world, steps).await {
                Ok(prediction) => match analysis::compare(&result, prediction) {
                    Ok(comparison) => result.prediction = Some(comparison),
                    Err(error) => result.prediction_error = Some(error),
                },
                Err(_) => result.prediction_error = Some("Comparația NN nu este disponibilă. Pornește serviciul Python cu PyTorch și modelele L11; sunt acceptate doar definițiile originale Game of Life și difuzie.".into()),
            }
        }
    }
    Ok(Json(result))
}

type ApiError = (StatusCode, Json<ErrorResponse>);

fn network_error(error: InterpretationError) -> ApiError {
    match error {
        InterpretationError::Rejected(reason) => {
            error_response(StatusCode::UNPROCESSABLE_ENTITY, reason)
        }
        _ => error_response(
            StatusCode::SERVICE_UNAVAILABLE,
            "Rețelele neuronale nu răspund. Pornește serviciul Python cu PyTorch.".into(),
        ),
    }
}

async fn blocking<T: Send + 'static>(
    work: impl FnOnce() -> T + Send + 'static,
) -> Result<T, ApiError> {
    tokio::task::spawn_blocking(work).await.map_err(|_| {
        error_response(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Worker could not complete".into(),
        )
    })
}

fn network_options(signature: &Signature, catalog: &[CatalogEntry]) -> Vec<NetworkOption> {
    let fitting = signature.fitting(catalog.to_vec());
    let rest = catalog
        .iter()
        .filter(|entry| !fitting.iter().any(|fit| fit.id == entry.id));
    fitting
        .iter()
        .map(|entry| NetworkOption {
            id: entry.id.clone(),
            name: entry.name.clone(),
            fits: true,
            reason: None,
        })
        .chain(rest.map(|entry| NetworkOption {
            id: entry.id.clone(),
            name: entry.name.clone(),
            fits: false,
            reason: Some(signature.why_not(entry)),
        }))
        .collect()
}

async fn network_rollout(
    State(state): State<AppState>,
    path: Result<Path<i64>, PathRejection>,
    query: Result<Query<NetworkQuery>, QueryRejection>,
) -> Result<Json<NetworkRollout>, ApiError> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let Query(NetworkQuery { from, model }) =
        query.map_err(|error| error_response(error.status(), error.body_text()))?;
    let stored = simulation_store::get_step(&state.db, id)
        .await
        .map_err(storage_error)?
        .ok_or_else(|| error_response(StatusCode::NOT_FOUND, "Simulation not found".into()))?;
    let request = stored.request.clone();
    let plan = blocking(move || analysis::network_plan(&request))
        .await?
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    let catalog = state.interpreter.catalog().await.map_err(network_error)?;
    let signature = plan.signature.clone();
    let networks = network_options(&signature, &catalog);
    let mut rollout = NetworkRollout {
        available: false,
        reason: None,
        trainable: signature.trainable().is_ok(),
        model: None,
        network: None,
        kind: None,
        comparison: None,
        rule: None,
        rule_bits: None,
        networks,
        max_generation: plan.max_generation,
        generations: vec![],
    };
    let fitting = signature.fitting(catalog);
    let entry = match model {
        Some(id) => fitting
            .into_iter()
            .find(|entry| entry.id == id)
            .ok_or_else(|| {
                error_response(
                    StatusCode::UNPROCESSABLE_ENTITY,
                    "Această rețea nu se potrivește regulii simulării.".into(),
                )
            })?,
        None => match fitting.into_iter().next() {
            Some(entry) => entry,
            None => {
                rollout.reason = Some(signature.no_network());
                return Ok(Json(rollout));
            }
        },
    };
    let steps = stored.current.generation.min(plan.max_generation);
    if from > steps {
        return Err(error_response(
            StatusCode::BAD_REQUEST,
            format!("Rețeaua are generațiile 0–{steps}."),
        ));
    }
    let (grid, border) = signature
        .input(
            &entry,
            &stored.request.automaton,
            &stored.request.initial_world,
        )
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    let answer = state
        .interpreter
        .rollout(&serde_json::json!({
            "network": entry.id,
            "rule": signature.rule_input(&entry),
            "grid": grid,
            "border": border,
            "steps": steps,
            "from": from,
            "seed": stored.request.seed,
        }))
        .await
        .map_err(network_error)?;
    let model = answer.model.clone();
    let compared = signature.clone();
    let chosen = entry.clone();
    let generations = blocking(move || {
        if let Some(rule) = compared
            .values
            .as_ref()
            .filter(|_| matches!(chosen.kind, NetworkKind::Sandpile | NetworkKind::Diffusion))
        {
            return analysis::compare_values(&stored.request, rule, from, steps, answer);
        }
        let automaton = stored.request.automaton.clone();
        analysis::compare_rollout(
            &stored.request,
            |grid| compared.decode(&chosen, &automaton, grid),
            from,
            steps,
            answer,
        )
    })
    .await?
    .map_err(|error| error_response(StatusCode::BAD_GATEWAY, error))?;
    let (rule, rule_bits) = signature.label(&entry);
    rollout.available = true;
    rollout.model = Some(model);
    rollout.kind = Some(entry.kind);
    rollout.comparison = Some(signature.comparison(&entry));
    rollout.network = Some(entry.id);
    rollout.rule = rule;
    rollout.rule_bits = rule_bits;
    rollout.generations = generations;
    Ok(Json(rollout))
}

async fn list_networks(State(state): State<AppState>) -> Result<Json<Value>, ApiError> {
    let catalog = state.interpreter.catalog().await.map_err(network_error)?;
    Ok(Json(serde_json::json!({ "networks": catalog })))
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct NetworkRuleRequest {
    automaton: AutomatonDefinition,
    #[serde(default)]
    name: Option<String>,
}

fn checked_automaton(
    payload: Result<Json<NetworkRuleRequest>, JsonRejection>,
) -> Result<NetworkRuleRequest, ApiError> {
    let Json(request) =
        payload.map_err(|error| error_response(error.status(), error.body_text()))?;
    request
        .automaton
        .validate()
        .and_then(|_| validate_automaton_limits(&request.automaton))
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    Ok(request)
}

async fn match_network(
    State(state): State<AppState>,
    payload: Result<Json<NetworkRuleRequest>, JsonRejection>,
) -> Result<Json<NetworkMatch>, ApiError> {
    let NetworkRuleRequest { automaton, .. } = checked_automaton(payload)?;
    let signature = blocking(move || Signature::read(&automaton)).await?;
    let catalog = state.interpreter.catalog().await.map_err(network_error)?;
    let networks = network_options(&signature, &catalog);
    let first = signature.fitting(catalog).into_iter().next();
    let (rule, rule_bits) = first
        .as_ref()
        .map(|entry| signature.label(entry))
        .unwrap_or_default();
    Ok(Json(NetworkMatch {
        reason: first.is_none().then(|| signature.no_network()),
        trainable: signature.trainable().is_ok(),
        table: signature.trainable().ok().map(networks::describe),
        network: first.map(|entry| NetworkOption {
            id: entry.id,
            name: entry.name,
            fits: true,
            reason: None,
        }),
        rule,
        rule_bits,
        networks,
    }))
}

async fn train_network(
    State(state): State<AppState>,
    payload: Result<Json<NetworkRuleRequest>, JsonRejection>,
) -> Result<Json<Value>, ApiError> {
    let NetworkRuleRequest { automaton, name } = checked_automaton(payload)?;
    let name = name
        .map(|name| name.trim().to_owned())
        .filter(|name| !name.is_empty())
        .unwrap_or_else(|| automaton.name.clone());
    let reader = automaton.clone();
    let signature = blocking(move || Signature::read(&reader)).await?;
    let table = signature
        .trainable()
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?
        .clone();
    let border = rule_table::border(&automaton)
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    let types: Vec<String> = automaton
        .object_types
        .iter()
        .map(|t| t.name.clone())
        .collect();
    let sampled = table.clone();
    let frames = blocking(move || {
        let shape = networks::training_shape(&sampled);
        networks::training_frames(
            &automaton,
            &sampled,
            TRAINING_SIMULATIONS,
            TRAINING_STEPS,
            shape,
            1,
        )
    })
    .await?
    .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    let job = state
        .interpreter
        .train(&serde_json::json!({
            "name": name,
            "description": networks::describe(&table),
            "types": types,
            "border": border,
            "fingerprint": table.fingerprint(),
            "table": table,
            "frames": frames,
        }))
        .await
        .map_err(network_error)?;
    Ok(Json(job))
}

const TRAINING_SIMULATIONS: usize = 400;
const TRAINING_STEPS: usize = 10;

async fn training_job(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Json<Value>, ApiError> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let id = safe_id(&id)?;
    Ok(Json(
        state.interpreter.job(id).await.map_err(network_error)?,
    ))
}

async fn cancel_training(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Json<Value>, ApiError> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let id = safe_id(&id)?;
    Ok(Json(
        state
            .interpreter
            .cancel_job(id)
            .await
            .map_err(network_error)?,
    ))
}

async fn delete_network(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
) -> Result<Json<Value>, ApiError> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let id = safe_id(&id)?;
    Ok(Json(
        state
            .interpreter
            .delete_network(id)
            .await
            .map_err(network_error)?,
    ))
}

fn safe_id(id: &str) -> Result<&str, ApiError> {
    if id.is_empty() || id.len() > 64 || !id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
    {
        return Err(error_response(
            StatusCode::NOT_FOUND,
            "Network not found".into(),
        ));
    }
    Ok(id)
}

async fn interpret_automaton(
    State(state): State<AppState>,
    payload: Result<Json<InterpretationRequest>, JsonRejection>,
) -> Result<Json<InterpretationResponse>, (StatusCode, Json<ErrorResponse>)> {
    let Json(request) =
        payload.map_err(|error| error_response(error.status(), error.body_text()))?;
    request
        .validate()
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    let result = state
        .interpreter
        .interpret(&request)
        .await
        .map_err(|error| {
            let (status, message) = match error {
                InterpretationError::Unavailable => (
                    StatusCode::SERVICE_UNAVAILABLE,
                    "Interpretation service is unavailable",
                ),
                InterpretationError::TimedOut => (
                    StatusCode::GATEWAY_TIMEOUT,
                    "Interpretation service timed out",
                ),
                InterpretationError::InvalidResponse | InterpretationError::Rejected(_) => (
                    StatusCode::BAD_GATEWAY,
                    "Interpretation service returned an invalid response",
                ),
            };
            error_response(status, message.to_owned())
        })?;
    Ok(Json(result))
}

async fn list_simulations(
    State(state): State<AppState>,
    query: Result<Query<SimulationListQuery>, QueryRejection>,
) -> Result<Json<SimulationListResponse>, (StatusCode, Json<ErrorResponse>)> {
    let Query(query) = query.map_err(|error| error_response(error.status(), error.body_text()))?;
    if query.page == 0 || !(1..=100).contains(&query.page_size) {
        return Err(error_response(
            StatusCode::BAD_REQUEST,
            "page must be at least 1 and page_size must be between 1 and 100".to_owned(),
        ));
    }
    let result = simulation_store::list(&state.db, &query)
        .await
        .map_err(storage_error)?;
    Ok(Json(result))
}

async fn get_example(
    Path(name): Path<String>,
) -> Result<Json<SimulationRequest>, (StatusCode, Json<ErrorResponse>)> {
    let source = match name.as_str() {
        "game-of-life" => include_str!("../examples/game-of-life.json"),
        "forest-fire" => include_str!("../examples/forest-fire.json"),
        "diffusion" => include_str!("../examples/diffusion.json"),
        "artificial-ecosystem" => include_str!("../examples/artificial-ecosystem.json"),
        "rule-30" => include_str!("../examples/rule-30.json"),
        _ => {
            return Err(error_response(
                StatusCode::NOT_FOUND,
                "Example not found".to_owned(),
            ));
        }
    };
    let request = serde_json::from_str(source).map_err(|_| {
        error_response(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Example could not be loaded".to_owned(),
        )
    })?;
    Ok(Json(request))
}

async fn prepare_simulation(
    payload: Result<Json<SimulationPreparationRequest>, JsonRejection>,
) -> Result<Json<SimulationRequest>, (StatusCode, Json<ErrorResponse>)> {
    let Json(request) =
        payload.map_err(|error| error_response(error.status(), error.body_text()))?;

    let prepared = tokio::task::spawn_blocking(move || {
        let initial_world = world_initializer::generate(
            &request.automaton,
            &request.initialization,
            request.rows,
            request.columns,
            request.seed,
        )
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
        let prepared = SimulationRequest {
            automaton: request.automaton,
            initial_world,
            generations: 0,
            seed: request.seed,
            save_history: request.save_history,
        };
        let encoded = serde_json::to_vec(&prepared).map_err(|_| {
            error_response(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Prepared simulation could not be serialized".to_owned(),
            )
        })?;
        if encoded.len() > MAX_REQUEST_BODY_BYTES {
            return Err(error_response(
                StatusCode::UNPROCESSABLE_ENTITY,
                format!(
                    "Prepared simulation exceeds the {MAX_REQUEST_BODY_BYTES}-byte request limit. Reduce the grid size, agent count, or properties."
                ),
            ));
        }
        Ok(prepared)
    })
    .await
    .map_err(|_| {
        error_response(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Preparation worker could not complete".to_owned(),
        )
    })?;

    prepared.map(Json)
}

async fn validate_simulation(
    payload: Result<Json<SimulationRequest>, JsonRejection>,
) -> Result<Json<SimulationValidationResponse>, (StatusCode, Json<ErrorResponse>)> {
    let Json(request) =
        payload.map_err(|error| error_response(error.status(), error.body_text()))?;
    request
        .validate_limits()
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;

    tokio::task::spawn_blocking(move || {
        request
            .automaton
            .validate_world(&request.initial_world)
            .map_err(|error| format!("Generation 0: {error}"))
    })
    .await
    .map_err(|_| {
        error_response(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Validation worker could not complete".to_owned(),
        )
    })?
    .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;

    Ok(Json(SimulationValidationResponse { valid: true }))
}

async fn run_simulation(
    State(state): State<AppState>,
    payload: Result<Json<SimulationRequest>, JsonRejection>,
) -> Result<Json<SimulationResponse>, (StatusCode, Json<ErrorResponse>)> {
    let Json(request) =
        payload.map_err(|error| error_response(error.status(), error.body_text()))?;
    request
        .validate_limits()
        .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;

    let (request, history, checkpoint) = tokio::task::spawn_blocking(move || {
        let (history, checkpoint) = simulator::run_with_checkpoint(
            &request.automaton,
            &request.initial_world,
            request.generations,
            request.seed,
            request.save_history,
        )?;
        Ok::<_, String>((request, history, checkpoint))
    })
    .await
    .map_err(|_| {
        error_response(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Simulation worker could not complete".to_owned(),
        )
    })?
    .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;

    let id =
        simulation_store::save_with_checkpoint(&state.db, &request, &history, Some(&checkpoint))
            .await
            .map_err(storage_error)?;

    Ok(Json(SimulationResponse {
        id,
        seed: request.seed,
        history,
    }))
}

async fn step_simulation(
    State(state): State<AppState>,
    path: Result<Path<i64>, PathRejection>,
    payload: Result<Json<SimulationStepRequest>, JsonRejection>,
) -> Result<Json<SimulationGeneration>, (StatusCode, Json<ErrorResponse>)> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let Json(expected) =
        payload.map_err(|error| error_response(error.status(), error.body_text()))?;
    let stored = simulation_store::get_step(&state.db, id)
        .await
        .map_err(storage_error)?
        .ok_or_else(|| error_response(StatusCode::NOT_FOUND, "Simulation not found".to_owned()))?;
    if stored.current.generation != expected.generation {
        return Err(step_conflict());
    }
    let (mut request, previous_json, next, checkpoint) = tokio::task::spawn_blocking(move || {
        let request = stored.request;
        // Older records have no checkpoint: recover it once using their original seed.
        let checkpoint = match stored.checkpoint {
            Some(checkpoint) => checkpoint,
            None => {
                simulator::run_with_checkpoint(
                    &request.automaton,
                    &request.initial_world,
                    stored.current.generation,
                    request.seed,
                    false,
                )?
                .1
            }
        };
        let (next, checkpoint) = simulator::continue_step(
            &request.automaton,
            &stored.current,
            request.seed,
            checkpoint,
        )?;
        Ok::<_, String>((request, stored.request_json, next, checkpoint))
    })
    .await
    .map_err(|_| {
        error_response(
            StatusCode::INTERNAL_SERVER_ERROR,
            "Simulation worker could not complete".to_owned(),
        )
    })?
    .map_err(|error| error_response(StatusCode::UNPROCESSABLE_ENTITY, error))?;
    request.generations = next.generation;
    let saved = simulation_store::append_generation(
        &state.db,
        id,
        &previous_json,
        &request,
        &next,
        &checkpoint,
    )
    .await
    .map_err(storage_error)?;
    if !saved {
        return Err(step_conflict());
    }
    Ok(Json(next))
}

fn step_conflict() -> (StatusCode, Json<ErrorResponse>) {
    error_response(
        StatusCode::CONFLICT,
        "Simulation has advanced in another request. Reload before continuing.".to_owned(),
    )
}

async fn get_simulation(
    State(state): State<AppState>,
    path: Result<Path<i64>, PathRejection>,
) -> Result<Json<StoredSimulation>, (StatusCode, Json<ErrorResponse>)> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let simulation = simulation_store::get(&state.db, id)
        .await
        .map_err(storage_error)?
        .ok_or_else(|| error_response(StatusCode::NOT_FOUND, "Simulation not found".to_owned()))?;
    Ok(Json(simulation))
}

async fn delete_simulation(
    State(state): State<AppState>,
    path: Result<Path<i64>, PathRejection>,
) -> Result<StatusCode, (StatusCode, Json<ErrorResponse>)> {
    let Path(id) = path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let deleted = simulation_store::delete(&state.db, id)
        .await
        .map_err(storage_error)?;
    if !deleted {
        return Err(error_response(
            StatusCode::NOT_FOUND,
            "Simulation not found".to_owned(),
        ));
    }
    Ok(StatusCode::NO_CONTENT)
}

async fn get_generation(
    State(state): State<AppState>,
    path: Result<Path<(i64, i64)>, PathRejection>,
) -> Result<Json<SimulationGeneration>, (StatusCode, Json<ErrorResponse>)> {
    let Path((id, generation)) =
        path.map_err(|error| error_response(error.status(), error.body_text()))?;
    let snapshot = simulation_store::get_generation(&state.db, id, generation)
        .await
        .map_err(storage_error)?
        .ok_or_else(|| {
            error_response(
                StatusCode::NOT_FOUND,
                "Generation not found or not saved".to_owned(),
            )
        })?;
    Ok(Json(snapshot))
}

fn storage_error(error: sqlx::Error) -> (StatusCode, Json<ErrorResponse>) {
    eprintln!("Simulation storage error: {error}");
    error_response(
        StatusCode::INTERNAL_SERVER_ERROR,
        "Simulation storage operation failed".to_owned(),
    )
}

fn error_response(status: StatusCode, error: String) -> (StatusCode, Json<ErrorResponse>) {
    (status, Json(ErrorResponse { error }))
}
