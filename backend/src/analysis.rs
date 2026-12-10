//! Read-only questions answered by replaying the original world and seed.
use std::{collections::HashMap, sync::Arc};

use serde::{Deserialize, Serialize};

use crate::{
    models::{
        action::{Action, NeighborSelection},
        automaton::AutomatonDefinition,
        position::Position,
        simulation::{SimulationRequest, world_history_units},
        world::World,
    },
    networks::{NetworkKind, Signature},
    simulator,
    value_rule::{ValueFamily, ValueRule},
};

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AnalysisRequest {
    pub generation: usize,
    pub type_id: u8,
    #[serde(default)]
    pub pattern: Option<Vec<Vec<u8>>>,
    #[serde(default)]
    pub target_world: Option<World>,
    #[serde(default)]
    pub compare_prediction: bool,
}

#[derive(Debug, Serialize)]
pub struct AnalysisResponse {
    pub generation: usize,
    pub world: World,
    pub type_id: u8,
    pub cell_count: usize,
    pub agent_count: usize,
    pub deterministic: bool,
    pub stable_from: Option<usize>,
    pub repetition: Option<Repetition>,
    pub repetition_search_complete: bool,
    pub pattern: Option<PatternResult>,
    pub prediction: Option<PredictionComparison>,
    pub prediction_error: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct Repetition {
    pub first_generation: usize,
    pub repeated_generation: usize,
    pub period: usize,
    pub proven_cycle: bool,
}

#[derive(Debug, Serialize)]
pub struct PatternResult {
    pub full_configuration: bool,
    pub found_at: Option<usize>,
    pub position: Option<Position>,
    pub absence_proven: bool,
}

#[derive(Debug, Serialize)]
pub struct PredictionComparison {
    pub model: String,
    pub mismatched_cells: usize,
    pub mean_absolute_error: Option<f64>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PredictionResponse {
    pub model: String,
    pub world: World,
}

pub const NETWORK_MAX_STEPS: usize = 1000;
const NETWORK_MAX_CELL_STEPS: usize = 1_000_000;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RolloutResponse {
    pub model: String,
    pub generations: Vec<Vec<Vec<f64>>>,
}

#[derive(Debug, Serialize)]
pub struct NetworkRollout {
    pub available: bool,
    pub reason: Option<String>,
    pub trainable: bool,
    pub model: Option<String>,
    pub network: Option<String>,
    pub kind: Option<NetworkKind>,
    pub comparison: Option<&'static str>,
    pub rule: Option<String>,
    pub rule_bits: Option<String>,
    pub networks: Vec<NetworkOption>,
    pub max_generation: usize,
    pub generations: Vec<NetworkGeneration>,
}

#[derive(Debug, Serialize)]
pub struct NetworkOption {
    pub id: String,
    pub name: String,
    pub fits: bool,
    pub reason: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct NetworkMatch {
    pub network: Option<NetworkOption>,
    pub rule: Option<String>,
    pub rule_bits: Option<String>,
    pub reason: Option<String>,
    pub trainable: bool,
    pub table: Option<String>,
    pub networks: Vec<NetworkOption>,
}

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NetworkQuery {
    #[serde(default)]
    pub from: usize,
    #[serde(default)]
    pub model: Option<String>,
}

#[derive(Debug, Serialize)]
pub struct NetworkGeneration {
    pub generation: usize,
    pub simulator: Vec<Vec<u8>>,
    pub network: Vec<Vec<u8>>,
    pub mismatched_cells: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub values: Option<ValueGeneration>,
}

#[derive(Debug, Serialize)]
pub struct ValueGeneration {
    pub simulator: Vec<Vec<f64>>,
    pub network: Vec<Vec<f64>>,
    pub mean_error: f64,
    pub max_error: f64,
}

#[derive(Debug, Clone)]
pub struct NetworkPlan {
    pub signature: Arc<Signature>,
    pub max_generation: usize,
}

pub fn network_plan(saved: &SimulationRequest) -> Result<NetworkPlan, String> {
    if !saved.initial_world.agents.is_empty() {
        return Err(
            "Simularea are agenți; rețelele pe grilă învață doar reguli locale ale celulelor."
                .into(),
        );
    }
    let cells = saved.initial_world.height() * saved.initial_world.width();
    let max_generation = NETWORK_MAX_STEPS.min(NETWORK_MAX_CELL_STEPS / cells.max(1));
    if max_generation == 0 {
        return Err("Grila este prea mare pentru rețeaua neuronală.".into());
    }
    Ok(NetworkPlan {
        signature: Signature::read(&saved.automaton),
        max_generation,
    })
}

pub fn compare_rollout(
    saved: &SimulationRequest,
    decode: impl Fn(&[Vec<f64>]) -> Result<Vec<Vec<u8>>, String>,
    from: usize,
    steps: usize,
    rollout: RolloutResponse,
) -> Result<Vec<NetworkGeneration>, String> {
    let (frames, _) = simulator::run_with_checkpoint(
        &saved.automaton,
        &saved.initial_world,
        steps,
        saved.seed,
        true,
    )?;
    if rollout.model.trim().is_empty()
        || from > steps
        || rollout.generations.len() != steps + 1 - from
        || frames.len() != steps + 1
    {
        return Err("Rețeaua a returnat alt număr de generații.".into());
    }
    let rows = saved.initial_world.height();
    let columns = saved.initial_world.width();
    let generations = frames
        .into_iter()
        .skip(from)
        .zip(rollout.generations)
        .map(|(frame, network)| {
            if network.len() != rows || network.iter().any(|row| row.len() != columns) {
                return Err("Rețeaua a returnat o grilă incompatibilă.".to_owned());
            }
            let simulator: Vec<Vec<u8>> = frame
                .world
                .cells
                .iter()
                .map(|row| row.iter().map(|cell| cell.type_id).collect())
                .collect();
            let network = decode(&network)?;
            let mismatched_cells = simulator
                .iter()
                .flatten()
                .zip(network.iter().flatten())
                .filter(|(expected, actual)| expected != actual)
                .count();
            Ok(NetworkGeneration {
                generation: frame.generation,
                simulator,
                network,
                mismatched_cells,
                values: None,
            })
        })
        .collect::<Result<Vec<_>, _>>()?;
    if from == 0 && generations[0].mismatched_cells != 0 {
        return Err("Rețeaua trebuie să pornească din lumea inițială.".into());
    }
    Ok(generations)
}

pub fn compare_values(
    saved: &SimulationRequest,
    rule: &ValueRule,
    from: usize,
    steps: usize,
    rollout: RolloutResponse,
) -> Result<Vec<NetworkGeneration>, String> {
    let (frames, _) = simulator::run_with_checkpoint(
        &saved.automaton,
        &saved.initial_world,
        steps,
        saved.seed,
        true,
    )?;
    if rollout.model.trim().is_empty()
        || from > steps
        || rollout.generations.len() != steps + 1 - from
        || frames.len() != steps + 1
    {
        return Err("Rețeaua a returnat alt număr de generații.".into());
    }
    let (rows, columns) = (saved.initial_world.height(), saved.initial_world.width());
    let precision = match rule.family {
        ValueFamily::Sandpile => 0.5,
        ValueFamily::Diffusion => 0.05,
    };
    frames
        .into_iter()
        .skip(from)
        .zip(rollout.generations)
        .map(|(frame, network)| {
            if network.len() != rows
                || network
                    .iter()
                    .any(|row| row.len() != columns || row.iter().any(|v| !v.is_finite()))
            {
                return Err("Rețeaua a returnat o grilă incompatibilă.".to_owned());
            }
            let simulator = rule.values(&frame.world)?;
            let errors: Vec<f64> = simulator
                .iter()
                .flatten()
                .zip(network.iter().flatten())
                .map(|(expected, actual)| (expected - actual).abs())
                .collect();
            Ok(NetworkGeneration {
                generation: frame.generation,
                simulator: vec![],
                network: vec![],
                mismatched_cells: errors.iter().filter(|e| **e >= precision).count(),
                values: Some(ValueGeneration {
                    mean_error: errors.iter().sum::<f64>() / errors.len().max(1) as f64,
                    max_error: errors.iter().copied().fold(0.0, f64::max),
                    simulator,
                    network,
                }),
            })
        })
        .collect()
}

fn deterministic(automaton: &AutomatonDefinition) -> bool {
    automaton.rules.iter().all(|rule| {
        matches!(rule.probability.constant_value(), Some(0.0 | 1.0))
            && rule.actions.iter().all(|action| {
                !matches!(
                    action,
                    // Spawning also changes the hidden ID counter, so world equality is insufficient.
                    Action::SpawnAgent { .. }
                        | Action::MoveToFreeNeighbor {
                            selection: NeighborSelection::Random,
                            ..
                        }
                        | Action::MoveToFreeCell {
                            selection: NeighborSelection::Random,
                            ..
                        }
                        | Action::RemoveNeighborAgent {
                            selection: NeighborSelection::Random,
                            ..
                        }
                )
            })
    })
}

pub fn analyze(
    saved: &SimulationRequest,
    query: &AnalysisRequest,
) -> Result<AnalysisResponse, String> {
    if query.generation > 1000 {
        return Err("Analiza acceptă cel mult 1000 de pași de la starea inițială.".into());
    }
    saved.automaton.object_type(query.type_id)?;
    let rows = saved.initial_world.height();
    let columns = saved.initial_world.width();
    if query.pattern.is_some() && query.target_world.is_some() {
        return Err("Alege un tipar sau o configurație completă, fără a le combina.".into());
    }
    let target_key = if let Some(target) = &query.target_world {
        saved.automaton.validate_world(target)?;
        if target.height() != rows || target.width() != columns {
            return Err("Configurația căutată trebuie să aibă dimensiunile lumii inițiale.".into());
        }
        Some(serde_json::to_vec(target).map_err(|error| error.to_string())?)
    } else {
        None
    };
    if let Some(pattern) = &query.pattern {
        let width = pattern.first().map_or(0, Vec::len);
        if pattern.is_empty()
            || width == 0
            || pattern.len() > rows
            || width > columns
            || pattern.iter().any(|row| row.len() != width)
        {
            return Err(
                "Tiparul trebuie să fie o matrice dreptunghiulară nevidă, cel mult cât grila."
                    .into(),
            );
        }
        for id in pattern.iter().flatten() {
            saved.automaton.object_type(*id)?;
        }
        let work = (rows as u128)
            * (columns as u128)
            * (pattern.len() as u128)
            * (width as u128)
            * (query.generation as u128 + 1);
        if work > 20_000_000 {
            return Err(
                "Căutarea tiparului depășește 20000000 de comparații estimate. Redu tiparul sau N."
                    .into(),
            );
        }
    }
    let max_properties = saved
        .automaton
        .object_types
        .iter()
        .map(|t| t.properties.len())
        .max()
        .unwrap_or(0);
    let minimum_work = (rows as u128)
        * (columns as u128)
        * (max_properties as u128 + 1)
        * (query.generation as u128 + 1);
    if minimum_work > 2_000_000 {
        return Err(
            "Analiza depășește 2000000 de unități de stare/proprietăți. Redu N sau grila.".into(),
        );
    }
    let (mut frames, mut checkpoint) = simulator::run_with_checkpoint(
        &saved.automaton,
        &saved.initial_world,
        0,
        saved.seed,
        false,
    )?;
    let mut current = frames.pop().unwrap();
    let mut seen = HashMap::new();
    let mut bytes = 0;
    let mut units = 0usize;
    let deterministic = deterministic(&saved.automaton);
    let mut repetition = None;
    let mut repetition_search_complete = true;
    let mut pattern = (query.pattern.is_some() || target_key.is_some()).then(|| PatternResult {
        full_configuration: target_key.is_some(),
        found_at: None,
        position: None,
        absence_proven: false,
    });
    loop {
        units = units
            .checked_add(world_history_units(&current.world, max_properties).unwrap_or(usize::MAX))
            .filter(|value| *value <= 2_000_000)
            .ok_or(
                "Analiza depășește 2000000 de unități de stare/proprietăți. Redu N sau grila.",
            )?;
        if repetition.is_none() {
            let key = serde_json::to_vec(&current.world).map_err(|e| e.to_string())?;
            if let Some(first) = seen.get(&key) {
                repetition = Some(Repetition {
                    first_generation: *first,
                    repeated_generation: current.generation,
                    period: current.generation - first,
                    proven_cycle: deterministic,
                });
            } else if bytes + key.len() <= 8 * 1024 * 1024 {
                bytes += key.len();
                seen.insert(key, current.generation);
            } else {
                repetition_search_complete = false;
            }
        }
        if let (Some(wanted), Some(result)) = (&query.pattern, &mut pattern)
            && result.found_at.is_none()
        {
            'search: for row in 0..=rows - wanted.len() {
                for col in 0..=columns - wanted[0].len() {
                    if wanted.iter().enumerate().all(|(r, line)| {
                        line.iter()
                            .enumerate()
                            .all(|(c, id)| current.world.cells[row + r][col + c].type_id == *id)
                    }) {
                        result.found_at = Some(current.generation);
                        result.position = Some(Position { row, col });
                        break 'search;
                    }
                }
            }
        }
        if let (Some(target), Some(result)) = (&target_key, &mut pattern)
            && result.found_at.is_none()
            && serde_json::to_vec(&current.world).map_err(|error| error.to_string())? == *target
        {
            result.found_at = Some(current.generation);
        }
        if current.generation == query.generation {
            break;
        }
        (current, checkpoint) =
            simulator::continue_step(&saved.automaton, &current, saved.seed, checkpoint)?;
    }
    if let Some(result) = &mut pattern {
        result.absence_proven =
            result.found_at.is_none() && repetition.as_ref().is_some_and(|r| r.proven_cycle);
    }
    let stable_from = repetition
        .as_ref()
        .filter(|r| r.proven_cycle && r.period == 1)
        .map(|r| r.first_generation);
    Ok(AnalysisResponse {
        generation: query.generation,
        cell_count: current
            .world
            .cells
            .iter()
            .flatten()
            .filter(|c| c.type_id == query.type_id)
            .count(),
        agent_count: current
            .world
            .agents
            .iter()
            .filter(|a| a.state.type_id == query.type_id)
            .count(),
        world: current.world,
        type_id: query.type_id,
        deterministic,
        stable_from,
        repetition,
        repetition_search_complete,
        pattern,
        prediction: None,
        prediction_error: None,
    })
}

pub fn compare(
    result: &AnalysisResponse,
    prediction: PredictionResponse,
) -> Result<PredictionComparison, String> {
    let expected = &result.world;
    let actual = &prediction.world;
    actual.validate()?;
    if prediction.model.trim().is_empty()
        || !actual.agents.is_empty()
        || actual.height() != expected.height()
        || actual.width() != expected.width()
    {
        return Err("Modelul NN a returnat o grilă incompatibilă.".into());
    }
    let mut mismatched_cells = 0;
    let mut absolute_error = 0.0;
    let mut properties = 0;
    for (a, b) in actual
        .cells
        .iter()
        .flatten()
        .zip(expected.cells.iter().flatten())
    {
        if a.properties.keys().ne(b.properties.keys()) {
            return Err("Proprietăți NN incompatibile.".into());
        }
        if a.type_id != b.type_id {
            mismatched_cells += 1;
        }
        for (name, value) in &a.properties {
            if !value.is_finite() {
                return Err("Predicție NN nevalidă.".into());
            }
            absolute_error += (value - b.properties[name]).abs();
            properties += 1;
        }
    }
    Ok(PredictionComparison {
        model: prediction.model,
        mismatched_cells,
        mean_absolute_error: (properties > 0).then(|| absolute_error / properties as f64),
    })
}
