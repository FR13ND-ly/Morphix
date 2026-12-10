use std::{error::Error, time::Duration};

use reqwest::{Client, Method, Url, redirect::Policy};
use serde::{Serialize, de::DeserializeOwned};
use serde_json::Value;

use crate::{
    models::interpretation::{InterpretationRequest, InterpretationResponse},
    networks::CatalogEntry,
};

const MAX_RESPONSE_BYTES: usize = 256 * 1024;
const MAX_ROLLOUT_BYTES: usize = 4 * 1024 * 1024;

#[derive(Clone)]
pub struct InterpretationClient {
    http: Client,
    url: Url,
}

#[derive(Debug)]
pub enum InterpretationError {
    Unavailable,
    TimedOut,
    InvalidResponse,
    Rejected(String),
}

impl InterpretationClient {
    pub fn new(url: &str, timeout: Duration) -> Result<Self, Box<dyn Error>> {
        let url = Url::parse(url)?;
        if url.scheme() != "http" || url.host_str().is_none() {
            return Err("Interpretation URL must be an HTTP URL for the Python service".into());
        }
        if timeout.is_zero() {
            return Err("Interpretation timeout must be positive".into());
        }
        let http = Client::builder()
            .timeout(timeout)
            .redirect(Policy::none())
            .no_proxy()
            .build()?;
        Ok(Self { http, url })
    }

    pub async fn interpret(
        &self,
        request: &InterpretationRequest,
    ) -> Result<InterpretationResponse, InterpretationError> {
        let result: InterpretationResponse = self
            .post(self.url.clone(), request, MAX_RESPONSE_BYTES)
            .await?;
        result
            .validate()
            .map_err(|_| InterpretationError::InvalidResponse)?;
        Ok(result)
    }

    pub async fn predict(
        &self,
        automaton: &crate::models::automaton::AutomatonDefinition,
        world: &crate::models::world::World,
        steps: usize,
    ) -> Result<crate::analysis::PredictionResponse, InterpretationError> {
        let url = self
            .url
            .join("predict")
            .map_err(|_| InterpretationError::InvalidResponse)?;
        self.post(
            url,
            &serde_json::json!({"automaton":automaton,"world":world,"steps":steps}),
            MAX_RESPONSE_BYTES,
        )
        .await
    }

    pub async fn catalog(&self) -> Result<Vec<CatalogEntry>, InterpretationError> {
        #[derive(serde::Deserialize)]
        struct Catalog {
            networks: Vec<CatalogEntry>,
        }
        let catalog: Catalog = self
            .send(Method::GET, "networks", None, MAX_RESPONSE_BYTES)
            .await?;
        Ok(catalog.networks)
    }

    pub async fn rollout(
        &self,
        request: &Value,
    ) -> Result<crate::analysis::RolloutResponse, InterpretationError> {
        self.send(Method::POST, "rollout", Some(request), MAX_ROLLOUT_BYTES)
            .await
    }

    pub async fn train(&self, request: &Value) -> Result<Value, InterpretationError> {
        self.send(Method::POST, "train", Some(request), MAX_RESPONSE_BYTES)
            .await
    }

    pub async fn job(&self, id: &str) -> Result<Value, InterpretationError> {
        self.send(
            Method::GET,
            &format!("train/{id}"),
            None,
            MAX_RESPONSE_BYTES,
        )
        .await
    }

    pub async fn cancel_job(&self, id: &str) -> Result<Value, InterpretationError> {
        self.send(
            Method::DELETE,
            &format!("train/{id}"),
            None,
            MAX_RESPONSE_BYTES,
        )
        .await
    }

    pub async fn delete_network(&self, id: &str) -> Result<Value, InterpretationError> {
        self.send(
            Method::DELETE,
            &format!("networks/{id}"),
            None,
            MAX_RESPONSE_BYTES,
        )
        .await
    }

    async fn send<R: DeserializeOwned>(
        &self,
        method: Method,
        path: &str,
        body: Option<&Value>,
        limit: usize,
    ) -> Result<R, InterpretationError> {
        let url = self
            .url
            .join(path)
            .map_err(|_| InterpretationError::InvalidResponse)?;
        let mut request = self.http.request(method, url);
        if let Some(body) = body {
            request = request.json(body);
        }
        read(request.send().await.map_err(request_error)?, limit).await
    }

    async fn post<T: Serialize, R: DeserializeOwned>(
        &self,
        url: Url,
        request: &T,
        limit: usize,
    ) -> Result<R, InterpretationError> {
        let response = self
            .http
            .post(url)
            .json(request)
            .send()
            .await
            .map_err(request_error)?;
        read(response, limit).await
    }
}

async fn read<R: DeserializeOwned>(
    mut response: reqwest::Response,
    limit: usize,
) -> Result<R, InterpretationError> {
    let status = response.status();
    if response
        .content_length()
        .is_some_and(|size| size > limit as u64)
    {
        return Err(InterpretationError::InvalidResponse);
    }
    let mut body = Vec::new();
    while let Some(chunk) = response.chunk().await.map_err(request_error)? {
        if body.len() + chunk.len() > limit {
            return Err(InterpretationError::InvalidResponse);
        }
        body.extend_from_slice(&chunk);
    }
    if status.is_client_error() {
        let reason = serde_json::from_slice::<Value>(&body)
            .ok()
            .and_then(|value| value.get("error")?.as_str().map(str::to_owned))
            .unwrap_or_else(|| "Cererea a fost refuzată.".to_owned());
        return Err(InterpretationError::Rejected(reason));
    }
    if !status.is_success() {
        return Err(InterpretationError::InvalidResponse);
    }
    serde_json::from_slice(&body).map_err(|_| InterpretationError::InvalidResponse)
}

fn request_error(error: reqwest::Error) -> InterpretationError {
    if error.is_timeout() {
        InterpretationError::TimedOut
    } else {
        InterpretationError::Unavailable
    }
}
