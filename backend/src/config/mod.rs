pub mod db;
pub mod state;

use std::{env, net::SocketAddr, time::Duration};

pub struct Config {
    pub address: SocketAddr,
    pub database_url: String,
    pub interpretation_url: String,
    pub interpretation_timeout: Duration,
}

impl Config {
    pub fn from_env() -> Result<Self, Box<dyn std::error::Error>> {
        let timeout: u64 = value_or_default("INTERPRETATION_TIMEOUT_SECONDS", "10")?.parse()?;
        if timeout == 0 {
            return Err("INTERPRETATION_TIMEOUT_SECONDS must be positive".into());
        }
        Ok(Self {
            address: value_or_default("APP_ADDRESS", "127.0.0.1:3000")?.parse()?,
            database_url: value_or_default("DATABASE_URL", "sqlite://cellab.db")?,
            interpretation_url: value_or_default(
                "INTERPRETATION_URL",
                "http://127.0.0.1:8000/interpret",
            )?,
            interpretation_timeout: Duration::from_secs(timeout),
        })
    }
}

fn value_or_default(key: &str, default: &str) -> Result<String, env::VarError> {
    match env::var(key) {
        Ok(value) => Ok(value),
        Err(env::VarError::NotPresent) => Ok(default.to_owned()),
        Err(error) => Err(error),
    }
}
