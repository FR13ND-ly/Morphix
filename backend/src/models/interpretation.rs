use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

use super::{
    automaton::AutomatonDefinition,
    simulation::{MAX_HISTORY_UNITS, validate_automaton_limits, world_history_units},
    world::World,
};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InterpretationRequest {
    pub description: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "status", rename_all = "snake_case", deny_unknown_fields)]
pub enum InterpretationResponse {
    Ready {
        summary: String,
        automaton: AutomatonDefinition,
        initialization: Initialization,
    },
    NeedsClarification {
        questions: Vec<String>,
    },
    Unsupported {
        message: String,
    },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum Initialization {
    Random {
        cells: Vec<CellInitialization>,
        agents: Vec<AgentInitialization>,
    },
    Fixed {
        world: World,
    },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CellInitialization {
    pub type_id: u8,
    pub weight: f64,
    #[serde(default)]
    pub properties: BTreeMap<String, PropertyRange>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AgentInitialization {
    pub type_id: u8,
    pub count: usize,
    pub cell_type: Option<u8>,
    #[serde(default)]
    pub properties: BTreeMap<String, PropertyRange>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PropertyRange {
    pub min: f64,
    pub max: f64,
}

impl InterpretationRequest {
    pub fn validate(&self) -> Result<(), String> {
        if self.description.trim().is_empty() {
            return Err("Description must not be empty".to_owned());
        }
        Ok(())
    }
}

impl InterpretationResponse {
    pub fn validate(&self) -> Result<(), String> {
        match self {
            Self::Ready {
                summary,
                automaton,
                initialization,
            } => {
                if summary.trim().is_empty() {
                    return Err("Interpretation summary must not be empty".to_owned());
                }
                initialization.validate(automaton)
            }
            Self::NeedsClarification { questions } => {
                if questions.is_empty()
                    || questions.iter().any(|question| question.trim().is_empty())
                {
                    return Err("Clarification must contain non-empty questions".to_owned());
                }
                Ok(())
            }
            Self::Unsupported { message } => {
                if message.trim().is_empty() {
                    return Err("Unsupported interpretation must include a message".to_owned());
                }
                Ok(())
            }
        }
    }
}

impl Initialization {
    pub fn validate(&self, automaton: &AutomatonDefinition) -> Result<(), String> {
        validate_automaton_limits(automaton)?;

        match self {
            Self::Fixed { world } => {
                automaton.validate_world(world)?;
                let units = world_history_units(world, max_properties(automaton));
                validate_world_budget(units)
            }
            Self::Random { cells, agents } => {
                automaton.validate()?;
                let mut weight_sum = 0.0;
                for (index, cell) in cells.iter().enumerate() {
                    validate_properties(automaton, cell.type_id, &cell.properties)
                        .map_err(|error| format!("Cell group {index}: {error}"))?;
                    if !cell.weight.is_finite() || cell.weight < 0.0 {
                        return Err(format!(
                            "Cell group {index}: Weight must be finite and non-negative"
                        ));
                    }
                    weight_sum += cell.weight;
                }
                if !weight_sum.is_finite() || weight_sum <= 0.0 {
                    return Err("Cell weights must have a finite, positive sum".to_owned());
                }

                for (index, agent) in agents.iter().enumerate() {
                    validate_properties(automaton, agent.type_id, &agent.properties)
                        .map_err(|error| format!("Agent group {index}: {error}"))?;
                    if let Some(type_id) = agent.cell_type {
                        automaton
                            .object_type(type_id)
                            .map_err(|error| format!("Agent group {index}: Cell type: {error}"))?;
                        let terrain_can_occur = cells
                            .iter()
                            .any(|cell| cell.type_id == type_id && cell.weight > 0.0);
                        if agent.count > 0 && !terrain_can_occur {
                            return Err(format!(
                                "Agent group {index}: Cell type {type_id} has no positive weight"
                            ));
                        }
                    }
                }
                Ok(())
            }
        }
    }

    pub fn validate_for_grid(
        &self,
        automaton: &AutomatonDefinition,
        rows: usize,
        columns: usize,
    ) -> Result<(), String> {
        self.validate(automaton)?;
        if rows == 0 || columns == 0 {
            return Err("Grid dimensions must be positive".to_owned());
        }
        let cell_count = rows
            .checked_mul(columns)
            .ok_or_else(|| "Grid dimensions are too large".to_owned())?;

        match self {
            Self::Fixed { world } => {
                if rows != world.height() || columns != world.width() {
                    return Err("Grid dimensions must match the fixed world".to_owned());
                }
                Ok(())
            }
            Self::Random { agents, .. } => {
                let mut agent_count = 0usize;
                for agent in agents {
                    agent_count = agent_count
                        .checked_add(agent.count)
                        .ok_or_else(|| "Total agent count is too large".to_owned())?;
                }
                if agent_count > cell_count {
                    return Err("Agent count exceeds the number of grid cells".to_owned());
                }
                let units = cell_count
                    .checked_add(agent_count)
                    .and_then(|count| count.checked_mul(max_properties(automaton) + 1));
                validate_world_budget(units)
            }
        }
    }
}

fn validate_properties(
    automaton: &AutomatonDefinition,
    type_id: u8,
    properties: &BTreeMap<String, PropertyRange>,
) -> Result<(), String> {
    let object_type = automaton.object_type(type_id)?;
    for (name, range) in properties {
        let definition = object_type
            .properties
            .get(name)
            .ok_or_else(|| format!("Unknown property '{name}' for type {type_id}"))?;
        if range.min > range.max {
            return Err(format!(
                "Property '{name}': Minimum must not exceed maximum"
            ));
        }
        definition
            .validate_value(range.min)
            .map_err(|error| format!("Property '{name}' minimum: {error}"))?;
        definition
            .validate_value(range.max)
            .map_err(|error| format!("Property '{name}' maximum: {error}"))?;
    }
    Ok(())
}

fn max_properties(automaton: &AutomatonDefinition) -> usize {
    automaton
        .object_types
        .iter()
        .map(|object_type| object_type.properties.len())
        .max()
        .unwrap_or(0)
}

fn validate_world_budget(units: Option<usize>) -> Result<(), String> {
    if units.is_none_or(|count| count > MAX_HISTORY_UNITS) {
        return Err(format!(
            "Initial world exceeds {MAX_HISTORY_UNITS} state/property units"
        ));
    }
    Ok(())
}
