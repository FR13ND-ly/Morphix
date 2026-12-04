use std::time::Duration;

use axum::{
    Json, Router,
    body::{Body, to_bytes},
    http::{Request, StatusCode, header},
    routing::post,
};
use backend::{
    api,
    config::{db, state::AppState},
    interpretation_client::InterpretationClient,
    models::interpretation::InterpretationResponse,
};
use serde_json::{Value, json};
use tokio::{net::TcpListener, task::JoinHandle};
use tower::ServiceExt;

fn ready() -> Value {
    let example: Value =
        serde_json::from_str(include_str!("../examples/game-of-life.json")).unwrap();
    json!({
        "status": "ready", "summary": "Test interpretation: Game of Life",
        "automaton": example["automaton"],
        "initialization": {
            "kind": "random", "cells": [{"type_id": 0, "weight": 7}, {"type_id": 1, "weight": 3}],
            "agents": []
        }
    })
}

async fn service(app: Router, timeout: Duration) -> (InterpretationClient, JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}/interpret", listener.local_addr().unwrap());
    let task = tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });
    (InterpretationClient::new(&url, timeout).unwrap(), task)
}

async fn json_service(reply: Value) -> (InterpretationClient, JoinHandle<()>) {
    service(
        Router::new().route(
            "/interpret",
            post(move || {
                let reply = reply.clone();
                async move { Json(reply) }
            }),
        ),
        Duration::from_secs(2),
    )
    .await
}

async fn send(app: &Router, path: &str, body: String, content_type: &str) -> (StatusCode, Value) {
    let response = app
        .clone()
        .oneshot(
            Request::post(path)
                .header("content-type", content_type)
                .body(Body::from(body))
                .unwrap(),
        )
        .await
        .unwrap();
    let status = response.status();
    assert_eq!(response.headers()["content-type"], "application/json");
    let bytes = to_bytes(response.into_body(), 1024 * 1024).await.unwrap();
    (status, serde_json::from_slice(&bytes).unwrap())
}

async fn interpret(client: InterpretationClient) -> (StatusCode, Value) {
    let pool = db::connect("sqlite::memory:").await.unwrap();
    pool.close().await;
    let app = api::router().with_state(AppState {
        db: pool,
        interpreter: client,
    });
    send(
        &app,
        "/automata/interpret",
        json!({"description": "  O lume cu celule vii și moarte.  "}).to_string(),
        "application/json",
    )
    .await
}

#[tokio::test]
async fn forwards_the_description_and_preserves_all_three_valid_response_variants() {
    for reply in [
        ready(),
        json!({"status": "needs_clarification", "questions": ["Care este pragul de reproducere?"]}),
        json!({"status": "unsupported", "message": "This action is not supported"}),
    ] {
        let expected: InterpretationResponse = serde_json::from_value(reply.clone()).unwrap();
        let app = Router::new().route(
            "/interpret",
            post(move |Json(body): Json<Value>| {
                let reply = reply.clone();
                async move {
                    assert_eq!(
                        body,
                        json!({"description": "  O lume cu celule vii și moarte.  "})
                    );
                    Json(reply)
                }
            }),
        );
        let (client, task) = service(app, Duration::from_secs(2)).await;
        let (status, result) = interpret(client).await;
        task.abort();
        assert_eq!(status, StatusCode::OK, "{result}");
        assert_eq!(result, serde_json::to_value(expected).unwrap());
    }
}

#[tokio::test]
async fn interpreted_definitions_prepare_run_and_continue_with_storage_only_at_run() {
    let (client, task) = json_service(ready()).await;
    let pool = db::connect("sqlite::memory:").await.unwrap();
    let app = api::router().with_state(AppState {
        db: pool.clone(),
        interpreter: client,
    });
    let (status, interpreted) = send(
        &app,
        "/automata/interpret",
        json!({"description": "Game of Life"}).to_string(),
        "application/json",
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{interpreted}");
    task.abort();
    let preparation = json!({
        "automaton": interpreted["automaton"], "initialization": interpreted["initialization"],
        "rows": 10, "columns": 10, "seed": 42
    });
    let (status, prepared) = send(
        &app,
        "/simulations/prepare",
        preparation.to_string(),
        "application/json",
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{prepared}");
    for table in [
        "simulations",
        "simulation_generations",
        "simulation_checkpoints",
    ] {
        let count: i64 = sqlx::query_scalar(&format!("SELECT COUNT(*) FROM {table}"))
            .fetch_one(&pool)
            .await
            .unwrap();
        assert_eq!(count, 0, "{table}");
    }
    let (status, run) = send(
        &app,
        "/simulations/run",
        prepared.to_string(),
        "application/json",
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{run}");
    assert_eq!(run["history"][0]["world"], prepared["initial_world"]);
    let path = format!("/simulations/{}/step", run["id"]);
    let (status, next) = send(
        &app,
        &path,
        json!({"generation": 0}).to_string(),
        "application/json",
    )
    .await;
    assert_eq!(status, StatusCode::OK, "{next}");
    assert_eq!(next["generation"], 1);
    pool.close().await;
}

#[tokio::test]
async fn rejects_invalid_upstream_schemas_and_definitions_as_bad_gateway() {
    let mut unknown_type = ready();
    unknown_type["automaton"]["rules"][0]["actions"][0]["type_id"] = json!(99);
    let mut empty_weights = ready();
    empty_weights["initialization"]["cells"] = json!([]);
    let mut empty_summary = ready();
    empty_summary["summary"] = json!(" ");
    let mut unknown_field = ready();
    unknown_field["unexpected"] = json!(true);
    let mut deep = ready();
    for _ in 0..20 {
        deep["automaton"]["rules"][0]["condition"] = json!({
            "kind": "not", "args": deep["automaton"]["rules"][0]["condition"].clone()
        });
    }
    for reply in [
        unknown_type,
        empty_weights,
        empty_summary,
        unknown_field,
        deep,
        json!({"status": "unknown"}),
        json!({"status": "needs_clarification", "questions": []}),
        json!({"status": "unsupported", "message": " "}),
    ] {
        let (client, task) = json_service(reply).await;
        let (status, result) = interpret(client).await;
        task.abort();
        assert_eq!(status, StatusCode::BAD_GATEWAY, "{result}");
        assert_eq!(
            result,
            json!({"error": "Interpretation service returned an invalid response"})
        );
    }
}

#[tokio::test]
async fn malformed_json_and_unsuccessful_upstream_responses_do_not_leak_details() {
    for upstream_status in [
        StatusCode::OK,
        StatusCode::UNPROCESSABLE_ENTITY,
        StatusCode::INTERNAL_SERVER_ERROR,
    ] {
        let app = Router::new().route(
            "/interpret",
            post(move || async move { (upstream_status, "not JSON: private upstream details") }),
        );
        let (client, task) = service(app, Duration::from_secs(2)).await;
        let (status, result) = interpret(client).await;
        task.abort();
        assert_eq!(status, StatusCode::BAD_GATEWAY);
        assert!(!result.to_string().contains("private upstream"));
    }
}

#[tokio::test]
async fn upstream_redirects_are_not_followed() {
    let app = Router::new()
        .route(
            "/interpret",
            post(|| async {
                (
                    StatusCode::TEMPORARY_REDIRECT,
                    [(header::LOCATION, "/final")],
                )
            }),
        )
        .route("/final", post(|| async { Json(ready()) }));
    let (client, task) = service(app, Duration::from_secs(2)).await;
    let (status, result) = interpret(client).await;
    task.abort();
    assert_eq!(status, StatusCode::BAD_GATEWAY, "{result}");
}

#[tokio::test]
async fn oversized_upstream_responses_are_rejected_with_or_without_content_length() {
    for chunked in [false, true] {
        let body = json!({"status": "unsupported", "message": "x".repeat(300_000)}).to_string();
        let app = Router::new().route(
            "/interpret",
            post(move || {
                let body = body.clone();
                async move {
                    let body = if chunked {
                        Body::from_stream(futures_util::stream::iter([Ok::<
                            _,
                            std::convert::Infallible,
                        >(
                            body
                        )]))
                    } else {
                        Body::from(body)
                    };
                    axum::response::Response::new(body)
                }
            }),
        );
        let (client, task) = service(app, Duration::from_secs(2)).await;
        let (status, result) = interpret(client).await;
        task.abort();
        assert_eq!(status, StatusCode::BAD_GATEWAY, "{result}");
    }
}

#[tokio::test]
async fn broken_connection_returns_service_unavailable() {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("http://{}/interpret", listener.local_addr().unwrap());
    let task = tokio::spawn(async move {
        let (connection, _) = listener.accept().await.unwrap();
        drop(connection);
    });
    let client = InterpretationClient::new(&url, Duration::from_secs(2)).unwrap();
    let (status, result) = interpret(client).await;
    task.await.unwrap();
    assert_eq!(status, StatusCode::SERVICE_UNAVAILABLE);
    assert_eq!(
        result,
        json!({"error": "Interpretation service is unavailable"})
    );
}

#[tokio::test]
async fn slow_service_returns_gateway_timeout() {
    let app = Router::new().route(
        "/interpret",
        post(|| async {
            tokio::time::sleep(Duration::from_secs(1)).await;
            Json(ready())
        }),
    );
    let (client, task) = service(app, Duration::from_millis(100)).await;
    let (status, result) = interpret(client).await;
    task.abort();
    assert_eq!(status, StatusCode::GATEWAY_TIMEOUT);
    assert_eq!(result, json!({"error": "Interpretation service timed out"}));
}

#[tokio::test]
async fn invalid_requests_are_rejected_before_contacting_the_service() {
    let client =
        InterpretationClient::new("http://127.0.0.1:1/interpret", Duration::from_secs(1)).unwrap();
    let pool = db::connect("sqlite::memory:").await.unwrap();
    pool.close().await;
    let app = api::router().with_state(AppState {
        db: pool,
        interpreter: client,
    });
    for (body, content_type, expected) in [
        ("{".to_owned(), "application/json", StatusCode::BAD_REQUEST),
        (
            json!({"description": "text"}).to_string(),
            "text/plain",
            StatusCode::UNSUPPORTED_MEDIA_TYPE,
        ),
        (
            json!({"description": " \n "}).to_string(),
            "application/json",
            StatusCode::UNPROCESSABLE_ENTITY,
        ),
        (
            json!({"description": 12}).to_string(),
            "application/json",
            StatusCode::UNPROCESSABLE_ENTITY,
        ),
        (
            json!({"description": "text", "seed": 42}).to_string(),
            "application/json",
            StatusCode::UNPROCESSABLE_ENTITY,
        ),
        (
            json!({"description": "x".repeat(256 * 1024)}).to_string(),
            "application/json",
            StatusCode::PAYLOAD_TOO_LARGE,
        ),
    ] {
        let (status, result) = send(&app, "/automata/interpret", body, content_type).await;
        assert_eq!(status, expected, "{result}");
        assert!(result["error"].is_string());
    }
}

#[test]
fn client_configuration_rejects_invalid_urls_and_zero_timeouts() {
    for url in [
        "",
        "not a URL",
        "file:///tmp/interpret",
        "https://localhost/interpret",
    ] {
        assert!(InterpretationClient::new(url, Duration::from_secs(1)).is_err());
    }
    assert!(InterpretationClient::new("http://127.0.0.1:8000/interpret", Duration::ZERO).is_err());
}
