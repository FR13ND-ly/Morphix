use sqlx::SqlitePool;

use crate::interpretation_client::InterpretationClient;

#[derive(Clone)]
pub struct AppState {
    pub db: SqlitePool,
    pub interpreter: InterpretationClient,
}
