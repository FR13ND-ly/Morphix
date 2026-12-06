use std::{error::Error, time::Duration};

use reqwest::{Client, Url, redirect::Policy};
use serde::{Serialize, de::DeserializeOwned};

use crate::models::interpretation::{InterpretationRequest, InterpretationResponse};

const MAX_RESPONSE_BYTES: usize = 256 * 1024;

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
        let result: InterpretationResponse = self.post(self.url.clone(), request).await?;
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
        )
        .await
    }

    async fn post<T: Serialize, R: DeserializeOwned>(
        &self,
        url: Url,
        request: &T,
    ) -> Result<R, InterpretationError> {
        let mut response = self
            .http
            .post(url)
            .json(request)
            .send()
            .await
            .map_err(request_error)?;
        if !response.status().is_success()
            || response
                .content_length()
                .is_some_and(|size| size > MAX_RESPONSE_BYTES as u64)
        {
            return Err(InterpretationError::InvalidResponse);
        }

        let mut body = Vec::new();
        while let Some(chunk) = response.chunk().await.map_err(request_error)? {
            if body.len() + chunk.len() > MAX_RESPONSE_BYTES {
                return Err(InterpretationError::InvalidResponse);
            }
            body.extend_from_slice(&chunk);
        }
        serde_json::from_slice(&body).map_err(|_| InterpretationError::InvalidResponse)
    }
}

fn request_error(error: reqwest::Error) -> InterpretationError {
    if error.is_timeout() {
        InterpretationError::TimedOut
    } else {
        InterpretationError::Unavailable
    }
}
