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
