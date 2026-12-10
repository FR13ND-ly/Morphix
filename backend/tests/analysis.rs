mod common;

use axum::{
    body::{Body, to_bytes},
    http::{Request, StatusCode},
};
use backend::{
    analysis::{self, AnalysisRequest},
    api,
    config::db,
    models::simulation::SimulationRequest,
    networks::{CatalogEntry, Signature},
    rule_code::{self, RuleCode},
    simulation_store, simulator,
};
use serde_json::{Value, json};
use tower::ServiceExt;

fn life() -> SimulationRequest {
    serde_json::from_str(include_str!("../examples/game-of-life.json")).unwrap()
}

fn query(n: usize) -> AnalysisRequest {
    serde_json::from_value(json!({"generation":n,"type_id":1})).unwrap()
}

fn grid(request: &mut SimulationRequest, rows: &[&[u8]]) {
    request.initial_world.cells = serde_json::from_value(json!(
        rows.iter()
            .map(|row| row
                .iter()
                .map(|id| json!({"type_id":id,"properties":{}}))
                .collect::<Vec<_>>())
            .collect::<Vec<_>>()
    ))
    .unwrap();
    request.initial_world.agents.clear();
}

#[test]
fn n_zero_counts_initial_world_and_finds_initial_pattern() {
    let mut request = life();
    grid(&mut request, &[&[0, 1], &[1, 0]]);
    let mut q = query(0);
    q.pattern = Some(vec![vec![0, 1]]);
    let result = analysis::analyze(&request, &q).unwrap();
    assert_eq!(result.cell_count, 2);
    assert_eq!(result.pattern.unwrap().found_at, Some(0));
    assert_eq!(
        serde_json::to_value(result.world).unwrap(),
        serde_json::to_value(request.initial_world).unwrap()
    );
}

#[test]
fn blinker_proves_cycle_and_missing_pattern_absence() {
    let mut request = life();
    grid(
        &mut request,
        &[
            &[0, 0, 0, 0, 0],
            &[0, 0, 0, 0, 0],
            &[0, 1, 1, 1, 0],
            &[0, 0, 0, 0, 0],
            &[0, 0, 0, 0, 0],
        ],
    );
    let mut q = query(8);
    q.pattern = Some(vec![vec![1, 1], vec![1, 1]]);
    let result = analysis::analyze(&request, &q).unwrap();
    assert_eq!(result.cell_count, 3);
    assert!(result.stable_from.is_none());
    let cycle = result.repetition.unwrap();
    assert_eq!((cycle.first_generation, cycle.period), (0, 2));
    assert!(cycle.proven_cycle);
    assert!(result.pattern.unwrap().absence_proven);
}

#[test]
fn still_life_proves_stability() {
    let mut request = life();
    grid(&mut request, &[&[1, 1], &[1, 1]]);
    let result = analysis::analyze(&request, &query(5)).unwrap();
    assert_eq!(result.stable_from, Some(0));
    assert_eq!(result.repetition.unwrap().period, 1);
}

#[test]
fn absent_pattern_before_cycle_is_only_bounded_evidence() {
    let mut request = life();
    grid(&mut request, &[&[1, 0], &[0, 0]]);
    let mut q = query(0);
    q.pattern = Some(vec![vec![1, 1]]);
    let result = analysis::analyze(&request, &q).unwrap();
    assert!(!result.pattern.unwrap().absence_proven);
}

#[test]
fn stochastic_repetition_is_not_a_proof() {
    let mut request = life();
    grid(&mut request, &[&[0, 0], &[0, 0]]);
    request.automaton.rules[0].probability =
        serde_json::from_value(json!({"kind":"constant","args":0.5})).unwrap();
    let result = analysis::analyze(&request, &query(4)).unwrap();
    assert!(!result.deterministic);
    assert!(result.stable_from.is_none());
    assert!(!result.repetition.unwrap().proven_cycle);
}

#[test]
fn replay_matches_seeded_engine_with_agents_and_no_history() {
    let mut request: SimulationRequest =
        serde_json::from_str(include_str!("../examples/artificial-ecosystem.json")).unwrap();
    request.save_history = false;
    let q = serde_json::from_value(json!({"generation":15,"type_id":2})).unwrap();
    let result = analysis::analyze(&request, &q).unwrap();
    let frames = simulator::run(
        &request.automaton,
        &request.initial_world,
        15,
        request.seed,
        false,
    )
    .unwrap();
    assert_eq!(
        serde_json::to_value(&result.world).unwrap(),
        serde_json::to_value(&frames[0].world).unwrap()
    );
    assert_eq!(
        result.agent_count,
        result
            .world
            .agents
            .iter()
            .filter(|a| a.state.type_id == 2)
            .count()
    );
    assert!(!result.deterministic);
}

#[test]
fn random_movement_and_spawn_are_conservatively_excluded_from_proofs() {
    for action in [
        json!({"kind":"move_to_free_neighbor","selection":"random"}),
        json!({"kind":"spawn_agent","type_id":1,"row_offset":{"kind":"constant","args":0},"col_offset":{"kind":"constant","args":1}}),
    ] {
        let mut value = common::free_movement();
        value["automaton"]["rules"][0]["actions"] = json!([action]);
        let request = serde_json::from_value(value).unwrap();
        assert!(
            !analysis::analyze(&request, &query(0))
                .unwrap()
                .deterministic
        );
    }
}

#[test]
fn rejects_unknown_types_invalid_patterns_and_excessive_horizons() {
    for value in [
        json!({"generation":1001,"type_id":1}),
        json!({"generation":1,"type_id":99}),
        json!({"generation":1,"type_id":1,"pattern":[]}),
        json!({"generation":1,"type_id":1,"pattern":[[0,1],[1]]}),
        json!({"generation":1,"type_id":1,"pattern":[[99]]}),
    ] {
        assert!(analysis::analyze(&life(), &serde_json::from_value(value).unwrap()).is_err());
    }
}

#[test]
fn prediction_comparison_checks_shape_and_measures_error() {
    let result = analysis::analyze(&life(), &query(0)).unwrap();
    let mut predicted = serde_json::to_value(&result.world).unwrap();
    predicted["cells"][0][0]["type_id"] = json!(1 - result.world.cells[0][0].type_id);
    let metrics = analysis::compare(
        &result,
        serde_json::from_value(json!({"model":"test","world":predicted})).unwrap(),
    )
    .unwrap();
    assert_eq!(metrics.mismatched_cells, 1);
    assert_eq!(metrics.mean_absolute_error, None);
    assert!(
        analysis::compare(
            &result,
            serde_json::from_value(json!({"model":"test","world":{"cells":[],"agents":[]}}))
                .unwrap()
        )
        .is_err()
    );
}

fn rollout_from_simulator(
    request: &SimulationRequest,
    alive: u8,
    steps: usize,
) -> analysis::RolloutResponse {
    let (frames, _) = simulator::run_with_checkpoint(
        &request.automaton,
        &request.initial_world,
        steps,
        request.seed,
        true,
    )
    .unwrap();
    analysis::RolloutResponse {
        model: "test".into(),
        generations: frames
            .iter()
            .map(|frame| {
                rule_code::bits(&frame.world, alive)
                    .into_iter()
                    .map(|row| row.into_iter().map(f64::from).collect())
                    .collect()
            })
            .collect(),
    }
}

fn plan(request: &SimulationRequest) -> Result<(String, u8, usize), String> {
    let max_generation = analysis::network_plan(request)?.max_generation;
    let rule = rule_code::read_rule(&request.automaton, &request.initial_world)?;
    Ok((rule.code.name(), rule.alive, max_generation))
}

fn decode(
    request: &SimulationRequest,
) -> impl Fn(&[Vec<f64>]) -> Result<Vec<Vec<u8>>, String> + use<> {
    let signature = Signature::read(&request.automaton);
    let entry: CatalogEntry =
        serde_json::from_value(json!({"id":"life","name":"life","kind":"life-like"})).unwrap();
    let automaton = request.automaton.clone();
    move |grid| signature.decode(&entry, &automaton, grid)
}

fn swap_types(value: &mut Value) {
    match value {
        Value::Object(map) => {
            let type_is = map.get("kind") == Some(&json!("type_is"));
            for (key, item) in map.iter_mut() {
                if (key == "type_id" || key == "id" || (type_is && key == "args"))
                    && let Some(id) = item.as_u64().filter(|id| *id < 2)
                {
                    *item = json!(1 - id);
                    continue;
                }
                swap_types(item);
            }
        }
        Value::Array(items) => items.iter_mut().for_each(swap_types),
        _ => {}
    }
}

fn example(source: &str) -> SimulationRequest {
    serde_json::from_str(source).unwrap()
}

#[test]
fn network_reads_the_rule_of_two_state_automata() {
    let mut request = life();
    assert_eq!(plan(&request), Ok(("B3/S23".into(), 1, 1000)));
    request.automaton.name = "Joc".into();
    request.automaton.object_types[0].name = "mort".into();
    request.automaton.object_types[1].name = "viu".into();
    assert_eq!(plan(&request), Ok(("B3/S23".into(), 1, 1000)));

    request.automaton = RuleCode::life_like(&[3, 6], &[2, 3]).automaton();
    assert_eq!(plan(&request).unwrap().0, "B36/S23");

    let mut swapped = serde_json::to_value(life()).unwrap();
    swap_types(&mut swapped);
    let swapped: SimulationRequest = serde_json::from_value(swapped).unwrap();
    assert_eq!(plan(&swapped), Ok(("B3/S23".into(), 0, 1000)));

    let mut rule_30 = example(include_str!("../examples/rule-30.json"));
    assert_eq!(plan(&rule_30).unwrap().0, "Rule 30");
    let cell = rule_30.initial_world.cells[0][0].clone();
    rule_30.initial_world.cells = vec![vec![cell; 5]; 4];
    assert_eq!(plan(&rule_30).unwrap().0, "Rule 30");
    let mut row = life();
    row.initial_world.cells.truncate(1);
    assert_eq!(plan(&row).unwrap().0, "B3/S23");

    let mut wrapped = life();
    wrapped.automaton.boundary = serde_json::from_value(json!({"kind": "wrap"})).unwrap();
    let rule = rule_code::read_rule(&wrapped.automaton, &wrapped.initial_world).unwrap();
    assert_eq!((rule.code.name(), rule.wrap), ("B3/S23".into(), true));

    let mut big = life();
    let cell = big.initial_world.cells[0][0].clone();
    big.initial_world.cells = vec![vec![cell.clone(); 100]; 100];
    assert_eq!(plan(&big).unwrap().2, 100);
    big.initial_world.cells = vec![vec![cell; 1001]; 1000];
    assert!(plan(&big).is_err());
}

#[test]
fn network_refuses_rules_outside_its_families() {
    for request in [
        example(include_str!("../examples/diffusion.json")),
        example(include_str!("../examples/forest-fire.json")),
    ] {
        let error = plan(&request).unwrap_err();
        assert!(error.contains("două tipuri"), "{error}");
    }
    let ecosystem = example(include_str!("../examples/artificial-ecosystem.json"));
    assert!(plan(&ecosystem).unwrap_err().contains("agenți"));
    let mut random = life();
    let mut rules = serde_json::to_value(&random.automaton.rules).unwrap();
    rules[0]["probability"] = json!(0.5);
    random.automaton.rules = serde_json::from_value(rules).unwrap();
    assert!(plan(&random).is_err());
}

#[test]
fn network_rollout_is_compared_generation_by_generation() {
    let request = life();
    let mut rollout = rollout_from_simulator(&request, 1, 3);
    rollout.generations[2][0][0] = 1.0 - rollout.generations[2][0][0];
    let mut later = rollout_from_simulator(&request, 1, 3);
    later.generations.drain(..2);
    later.generations[0][0][0] = 1.0 - later.generations[0][0][0];
    let result = analysis::compare_rollout(&request, decode(&request), 0, 3, rollout).unwrap();
    assert_eq!(
        result
            .iter()
            .map(|g| (g.generation, g.mismatched_cells))
            .collect::<Vec<_>>(),
        vec![(0, 0), (1, 0), (2, 1), (3, 0)]
    );
    let result = analysis::compare_rollout(&request, decode(&request), 2, 3, later).unwrap();
    assert_eq!(
        result
            .iter()
            .map(|g| (g.generation, g.mismatched_cells))
            .collect::<Vec<_>>(),
        vec![(2, 1), (3, 0)]
    );
    let mut short = rollout_from_simulator(&request, 1, 3);
    short.generations.pop();
    assert!(analysis::compare_rollout(&request, decode(&request), 0, 3, short).is_err());
    let full = rollout_from_simulator(&request, 1, 3);
    assert!(analysis::compare_rollout(&request, decode(&request), 4, 3, full).is_err());
    let mut invalid = rollout_from_simulator(&request, 1, 3);
    invalid.generations[1][0][0] = 7.0;
    assert!(analysis::compare_rollout(&request, decode(&request), 0, 3, invalid).is_err());
    let mut moved = rollout_from_simulator(&request, 1, 3);
    moved.generations[0][0][0] = 1.0 - moved.generations[0][0][0];
    assert!(analysis::compare_rollout(&request, decode(&request), 0, 3, moved).is_err());

    let mut swapped = serde_json::to_value(life()).unwrap();
    swap_types(&mut swapped);
    let swapped: SimulationRequest = serde_json::from_value(swapped).unwrap();
    let bits = rollout_from_simulator(&request, 1, 3);
    let result = analysis::compare_rollout(&swapped, decode(&swapped), 0, 3, bits).unwrap();
    assert!(result.iter().all(|g| g.mismatched_cells == 0));
    assert_eq!(result[0].network, result[0].simulator);
    assert_eq!(result[0].network[1], vec![0, 0, 0]);
}

#[test]
fn analysis_rejects_excessive_work_before_replaying() {
    let mut request = life();
    let cell = request.initial_world.cells[0][0].clone();
    request.initial_world.cells = vec![vec![cell; 50]; 50];
    assert!(
        analysis::analyze(&request, &query(1000))
            .unwrap_err()
            .contains("2000000")
    );
    let mut q = query(1000);
    q.pattern = Some(vec![vec![0; 10]; 10]);
    assert!(
        analysis::analyze(&request, &q)
            .unwrap_err()
            .contains("20000000")
    );
}

#[test]
fn full_configuration_search_includes_numeric_properties() {
    let mut request: SimulationRequest =
        serde_json::from_str(include_str!("../examples/diffusion.json")).unwrap();
    request.initial_world=serde_json::from_value(json!({"cells":(0..3).map(|r| (0..3).map(|c|
        json!({"type_id":0,"properties":{"temperature":if r==1 && c==1 {100.0} else {0.0}}})).collect::<Vec<_>>()).collect::<Vec<_>>(),"agents":[]})).unwrap();
    let frames = simulator::run(
        &request.automaton,
        &request.initial_world,
        1,
        request.seed,
        false,
    )
    .unwrap();
    let mut q: AnalysisRequest =
        serde_json::from_value(json!({"generation":2,"type_id":0,"target_world":frames[0].world}))
            .unwrap();
    let found = analysis::analyze(&request, &q).unwrap().pattern.unwrap();
    assert!(found.full_configuration);
    assert_eq!(found.found_at, Some(1));
    assert!(found.position.is_none());
    q.target_world.as_mut().unwrap().cells[0][0]
        .properties
        .insert("temperature".into(), 0.12345);
    assert!(
        analysis::analyze(&request, &q)
            .unwrap()
            .pattern
            .unwrap()
            .found_at
            .is_none()
    );
}

#[test]
fn full_configuration_search_includes_agent_identity_and_position() {
    let request: SimulationRequest = serde_json::from_value(common::free_movement()).unwrap();
    let frames = simulator::run(
        &request.automaton,
        &request.initial_world,
        1,
        request.seed,
        false,
    )
    .unwrap();
    let mut q: AnalysisRequest =
        serde_json::from_value(json!({"generation":3,"type_id":1,"target_world":frames[0].world}))
            .unwrap();
    assert_eq!(
        analysis::analyze(&request, &q)
            .unwrap()
            .pattern
            .unwrap()
            .found_at,
        Some(1)
    );
    q.target_world.as_mut().unwrap().agents[0].id = 9999;
    assert!(
        analysis::analyze(&request, &q)
            .unwrap()
            .pattern
            .unwrap()
            .found_at
            .is_none()
    );
    q.pattern = Some(vec![vec![0]]);
    assert!(analysis::analyze(&request, &q).is_err());
}

async fn post(router: axum::Router, path: &str, body: Value) -> (StatusCode, Value) {
    let response = router
        .oneshot(
            Request::post(path)
                .header("content-type", "application/json")
                .body(Body::from(body.to_string()))
                .unwrap(),
        )
        .await
        .unwrap();
    let status = response.status();
    let bytes = to_bytes(response.into_body(), 2 * 1024 * 1024)
        .await
        .unwrap();
    (status, serde_json::from_slice(&bytes).unwrap())
}

#[tokio::test]
async fn analysis_is_read_only_and_nn_failure_keeps_exact_answers() {
    let pool = db::connect("sqlite::memory:").await.unwrap();
    let router = api::router().with_state(common::app_state(pool.clone()));
    let mut request = life();
    request.generations = 0;
    request.save_history = false;
    let (status, result) = post(
        router.clone(),
        "/simulations/run",
        serde_json::to_value(&request).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let id = result["id"].as_i64().unwrap();
    let (status, result) = post(
        router.clone(),
        &format!("/simulations/{id}/analyze"),
        json!({"generation":10,"type_id":1,"compare_prediction":true}),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(result["generation"], 10);
    assert!(result["prediction_error"].is_string());
    let stored = simulation_store::get(&pool, id).await.unwrap().unwrap();
    assert_eq!(stored.request.generations, 0);
    assert_eq!(stored.history.len(), 1);
    assert_eq!(stored.history[0].generation, 0);
    let (status, _) = post(
        router.clone(),
        "/simulations/999/analyze",
        json!({"generation":0,"type_id":0}),
    )
    .await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    let (status, _) = post(
        router,
        &format!("/simulations/{id}/analyze"),
        json!({"generation":1001,"type_id":0}),
    )
    .await;
    assert_eq!(status, StatusCode::UNPROCESSABLE_ENTITY);
    pool.close().await;
}

async fn fake_networks() -> String {
    use axum::{
        Json,
        routing::{get as get_route, post as post_route},
    };
    let app = axum::Router::new()
        .route(
            "/networks",
            get_route(|| async {
                Json(json!({"networks":[
                    {"id":"life-like","name":"Universală B/S","kind":"life-like","parameters":7169},
                    {"id":"other","name":"Dedicată","kind":"table","fingerprint":"0"},
                    {"id":"diffusion","name":"Regresie difuzie","kind":"diffusion"}
                ]}))
            }),
        )
        .route(
            "/rollout",
            post_route(|Json(body): Json<Value>| async move {
                let count = body["steps"].as_u64().unwrap() + 1 - body["from"].as_u64().unwrap();
                Json(json!({"model":"fake","generations":vec![body["grid"].clone(); count as usize]}))
            }),
        )
        .route(
            "/train",
            post_route(|Json(body): Json<Value>| async move {
                Json(json!({
                    "id":"job-1",
                    "frames":body["frames"].as_array().unwrap().len(),
                    "generations":body["frames"][0].as_array().unwrap().len(),
                    "neighborhoods":body["table"]["next"].as_array().unwrap().len(),
                    "border":body["border"],
                    "types":body["types"],
                }))
            }),
        )
        .layer(axum::extract::DefaultBodyLimit::max(16 * 1024 * 1024));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    format!("http://{address}/interpret")
}

async fn get(router: axum::Router, path: &str) -> (StatusCode, Value) {
    let response = router
        .oneshot(Request::get(path).body(Body::empty()).unwrap())
        .await
        .unwrap();
    let status = response.status();
    let bytes = to_bytes(response.into_body(), 2 * 1024 * 1024)
        .await
        .unwrap();
    (
        status,
        serde_json::from_slice(&bytes).unwrap_or(Value::Null),
    )
}

async fn saved(router: &axum::Router, sources: &[&str]) -> Vec<i64> {
    let mut ids = Vec::new();
    for source in sources {
        let mut request: SimulationRequest = serde_json::from_str(source).unwrap();
        request.generations = 0;
        let (status, result) = post(
            router.clone(),
            "/simulations/run",
            serde_json::to_value(&request).unwrap(),
        )
        .await;
        assert_eq!(status, StatusCode::OK);
        ids.push(result["id"].as_i64().unwrap());
    }
    ids
}

#[tokio::test]
async fn network_route_explains_unavailable_service() {
    let pool = db::connect("sqlite::memory:").await.unwrap();
    let router = api::router().with_state(common::app_state(pool.clone()));
    let ids = saved(&router, &[include_str!("../examples/game-of-life.json")]).await;
    for (path, expected) in [
        (
            format!("{}/network", ids[0]),
            StatusCode::SERVICE_UNAVAILABLE,
        ),
        (
            format!("{}/network?from=x", ids[0]),
            StatusCode::BAD_REQUEST,
        ),
        ("999/network".to_owned(), StatusCode::NOT_FOUND),
    ] {
        let (status, _) = get(router.clone(), &format!("/simulations/{path}")).await;
        assert_eq!(status, expected, "{path}");
    }
    let (status, _) = get(router.clone(), "/networks").await;
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    pool.close().await;
}

#[tokio::test]
async fn network_route_picks_a_fitting_network_or_says_why_none_fits() {
    let pool = db::connect("sqlite::memory:").await.unwrap();
    let mut state = common::app_state(pool.clone());
    state.interpreter = backend::interpretation_client::InterpretationClient::new(
        &fake_networks().await,
        std::time::Duration::from_secs(10),
    )
    .unwrap();
    let router = api::router().with_state(state);
    let ids = saved(
        &router,
        &[
            include_str!("../examples/game-of-life.json"),
            include_str!("../examples/diffusion.json"),
        ],
    )
    .await;

    let (status, result) = get(router.clone(), &format!("/simulations/{}/network", ids[0])).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(result["available"], true);
    assert_eq!(result["network"], "life-like");
    assert_eq!(result["kind"], "life-like");
    assert_eq!(result["comparison"], "cells");
    assert_eq!(result["rule"], "B3/S23");
    assert_eq!(result["generations"][0]["mismatched_cells"], 0);
    assert_eq!(result["networks"][0]["fits"], true);
    assert_eq!(result["networks"][1]["fits"], false);
    assert_eq!(result["networks"][1]["reason"], "a învățat altă regulă");
    for (path, expected) in [
        ("network?model=other", StatusCode::UNPROCESSABLE_ENTITY),
        ("network?model=life-like", StatusCode::OK),
        ("network?from=1", StatusCode::BAD_REQUEST),
    ] {
        let (status, _) = get(router.clone(), &format!("/simulations/{}/{path}", ids[0])).await;
        assert_eq!(status, expected, "{path}");
    }

    let (status, result) = get(router.clone(), &format!("/simulations/{}/network", ids[1])).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(result["network"], "diffusion");
    assert_eq!(result["comparison"], "values");
    assert_eq!(result["trainable"], false);
    assert_eq!(result["generations"][0]["values"]["max_error"], 0.0);
    assert_eq!(result["networks"][1]["fits"], false);
    assert!(
        result["networks"][1]["reason"]
            .as_str()
            .unwrap()
            .contains("proprietăți")
    );

    let highlife = RuleCode::life_like(&[3, 6], &[2, 3]).automaton();
    let (status, result) = post(
        router.clone(),
        "/networks/match",
        json!({ "automaton": highlife }),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(result["network"]["id"], "life-like");
    assert_eq!(result["rule"], "B36/S23");
    let fire: SimulationRequest =
        serde_json::from_str(include_str!("../examples/forest-fire.json")).unwrap();
    let (status, result) = post(
        router.clone(),
        "/networks/match",
        json!({ "automaton": fire.automaton }),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(result["network"], Value::Null);
    assert_eq!(result["trainable"], true);
    assert_eq!(
        result["table"],
        "3 tipuri · 8 vecini · 19.683 de vecinătăți · cu probabilități"
    );

    let (status, job) = post(
        router.clone(),
        "/networks/train",
        json!({ "automaton": fire.automaton, "name": "Incendiu" }),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(
        (&job["frames"], &job["generations"], &job["neighborhoods"]),
        (&json!(400), &json!(11), &json!(19_683))
    );
    assert_eq!(job["border"], 0);
    assert_eq!(job["types"], json!(["empty", "tree", "fire"]));
    let (status, job) = post(
        router.clone(),
        "/networks/train",
        json!({ "automaton": highlife }),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(job["neighborhoods"], 512);
    let (status, _) = get(router.clone(), "/networks/jobs/a.b").await;
    assert_eq!(status, StatusCode::NOT_FOUND);
    pool.close().await;
}
