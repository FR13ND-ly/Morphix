use std::collections::BTreeMap;

use chacha20::ChaCha12Rng;
use rand::{Rng, RngExt, SeedableRng};

use crate::models::{
    agent::Agent,
    automaton::AutomatonDefinition,
    interpretation::{Initialization, PropertyRange},
    position::Position,
    state::ObjectState,
    world::World,
};

pub fn generate(
    automaton: &AutomatonDefinition,
    initialization: &Initialization,
    rows: usize,
    columns: usize,
    seed: u64,
) -> Result<World, String> {
    initialization.validate_for_grid(automaton, rows, columns)?;

    let (cells, agents) = match initialization {
        Initialization::Fixed { world } => return Ok(world.clone()),
        Initialization::Random { cells, agents } => (cells, agents),
    };

    let mut rng = ChaCha12Rng::seed_from_u64(seed);
    let weight_sum: f64 = cells.iter().map(|cell| cell.weight).sum();
    let mut world = World {
        cells: Vec::with_capacity(rows),
        agents: Vec::new(),
    };

    for row in 0..rows {
        let mut states = Vec::with_capacity(columns);
        for col in 0..columns {
            let mut choice = rng.random::<f64>() * weight_sum;
            let mut selected = &cells[0];
            for cell in cells {
                if cell.weight == 0.0 {
                    continue;
                }
                selected = cell;
                if choice < cell.weight {
                    break;
                }
                choice -= cell.weight;
            }
            let state = create_state(automaton, selected.type_id, &selected.properties, &mut rng)
                .map_err(|error| format!("Cell ({row}, {col}): {error}"))?;
            states.push(state);
        }
        world.cells.push(states);
    }

    let mut available: Vec<usize> = (0..rows * columns).collect();
    for index in (1..available.len()).rev() {
        let other = rng.random_range(0..=index);
        available.swap(index, other);
    }
    let mut occupied = vec![false; rows * columns];

    // Reserve constrained terrain before placing agents that can live anywhere.
    for constrained in [true, false] {
        for (group_index, group) in agents.iter().enumerate() {
            if group.count == 0 || group.cell_type.is_some() != constrained {
                continue;
            }
            let mut eligible = Vec::new();
            for &index in &available {
                let cell = &world.cells[index / columns][index % columns];
                if group
                    .cell_type
                    .is_none_or(|type_id| cell.type_id == type_id)
                {
                    eligible.push(index);
                }
            }
            if eligible.len() < group.count {
                return Err(format!(
                    "Agent group {group_index}: Requested {} agents of type {}, but only {} permitted positions are available",
                    group.count,
                    group.type_id,
                    eligible.len()
                ));
            }
            for index in eligible.into_iter().take(group.count) {
                let state = create_state(automaton, group.type_id, &group.properties, &mut rng)
                    .map_err(|error| format!("Agent group {group_index}: {error}"))?;
                world.agents.push(Agent {
                    id: world.agents.len() as u64 + 1,
                    position: Position {
                        row: index / columns,
                        col: index % columns,
                    },
                    state,
                });
                occupied[index] = true;
            }
            available.retain(|index| !occupied[*index]);
        }
    }

    automaton.validate_world(&world)?;
    Ok(world)
}

fn create_state(
    automaton: &AutomatonDefinition,
    type_id: u8,
    properties: &BTreeMap<String, PropertyRange>,
    rng: &mut impl Rng,
) -> Result<ObjectState, String> {
    let object_type = automaton.object_type(type_id)?;
    let mut state = object_type.create_state()?;
    for (name, range) in properties {
        let integer_only = object_type.properties[name].integer_only;
        let value = sample_property(range, integer_only, rng);
        state.properties.insert(name.clone(), value);
    }
    Ok(state)
}

fn sample_property(range: &PropertyRange, integer_only: bool, rng: &mut impl Rng) -> f64 {
    if range.min == range.max {
        return range.min;
    }
    let fraction = rng.random::<f64>();
    let count = range.max - range.min + 1.0;
    let value = if integer_only && count.is_finite() {
        range.min + (fraction * count).floor()
    } else {
        // Weighted endpoints avoid overflow when max - min is not finite.
        let value = range.min * (1.0 - fraction) + range.max * fraction;
        if integer_only { value.floor() } else { value }
    };
    // Floating-point rounding must not produce a value outside the declared range.
    value.clamp(range.min, range.max)
}
