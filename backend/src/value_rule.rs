use std::collections::BTreeMap;

use chacha20::ChaCha12Rng;
use rand::{RngExt, SeedableRng};
use serde::Serialize;

use crate::{
    models::{
        automaton::{AutomatonDefinition, Boundary},
        state::ObjectState,
        world::World,
    },
    simulator,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum ValueFamily {
    Sandpile,
    Diffusion,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ValueRule {
    pub family: ValueFamily,
    pub property: String,
    pub border: Option<f64>,
}

const VON_NEUMANN: [(i32, i32); 4] = [(-1, 0), (0, -1), (0, 1), (1, 0)];

impl ValueRule {
    pub fn read(automaton: &AutomatonDefinition) -> Result<Self, String> {
        let outside = || "Nu este o regulă sandpile sau de difuzie.".to_owned();
        let [object_type] = automaton.object_types.as_slice() else {
            return Err(outside());
        };
        let mut properties = object_type.properties.iter();
        let (Some((property, definition)), None) = (properties.next(), properties.next()) else {
            return Err(outside());
        };
        let mut offsets = automaton.neighborhood.offsets.clone();
        offsets.sort_unstable();
        offsets.dedup();
        if offsets != VON_NEUMANN {
            return Err(outside());
        }
        let border = match &automaton.boundary {
            Boundary::Wrap => None,
            Boundary::Fixed { state } => Some(
                state
                    .properties
                    .get(property)
                    .copied()
                    .unwrap_or(definition.default_value),
            ),
        };
        let family = if definition.integer_only {
            ValueFamily::Sandpile
        } else {
            ValueFamily::Diffusion
        };
        let rule = Self {
            family,
            property: property.clone(),
            border,
        };
        let (low, high) = match family {
            ValueFamily::Sandpile => (
                definition.min_value.max(0.0),
                definition
                    .max_value
                    .min(definition.min_value.max(0.0) + 12.0),
            ),
            ValueFamily::Diffusion => (definition.min_value, definition.max_value),
        };
        if low.partial_cmp(&high) != Some(std::cmp::Ordering::Less) {
            return Err(outside());
        }
        let mut rng = ChaCha12Rng::seed_from_u64(23);
        for (seed, (rows, columns)) in [(1, (6, 7)), (2, (9, 5)), (3, (4, 4))] {
            let grid: Vec<Vec<f64>> = (0..rows)
                .map(|_| {
                    (0..columns)
                        .map(|_| match family {
                            ValueFamily::Sandpile => (low
                                + rng.random::<f64>() * (high - low + 1.0))
                                .floor()
                                .min(high),
                            ValueFamily::Diffusion => low + rng.random::<f64>() * (high - low),
                        })
                        .collect()
                })
                .collect();
            let world = rule.world(object_type.id, &grid);
            let next = simulator::run(automaton, &world, 1, seed, false)?
                .pop()
                .ok_or_else(outside)?
                .world;
            let expected = rule.next(&grid);
            let tolerance = 1e-9 * (high - low).abs().max(1.0);
            let actual = rule.values(&next)?;
            if actual
                .iter()
                .flatten()
                .zip(expected.iter().flatten())
                .any(|(a, e)| (a - e).abs() > tolerance)
            {
                return Err(outside());
            }
        }
        Ok(rule)
    }

    pub fn next(&self, grid: &[Vec<f64>]) -> Vec<Vec<f64>> {
        let rows = grid.len() as i32;
        let columns = grid.first().map_or(0, Vec::len) as i32;
        let at = |row: i32, col: i32| -> Option<f64> {
            if (0..rows).contains(&row) && (0..columns).contains(&col) {
                Some(grid[row as usize][col as usize])
            } else if self.border.is_none() {
                Some(grid[row.rem_euclid(rows) as usize][col.rem_euclid(columns) as usize])
            } else {
                None
            }
        };
        (0..rows)
            .map(|row| {
                (0..columns)
                    .map(|col| {
                        let value = grid[row as usize][col as usize];
                        let neighbors = VON_NEUMANN.iter().map(|(dr, dc)| at(row + dr, col + dc));
                        match self.family {
                            ValueFamily::Sandpile => {
                                let topples = |v: f64| if v >= 4.0 { 1.0 } else { 0.0 };
                                value - 4.0 * topples(value)
                                    + neighbors.flatten().map(topples).sum::<f64>()
                            }
                            ValueFamily::Diffusion => {
                                let border = self.border.unwrap_or(0.0);
                                (value + neighbors.map(|v| v.unwrap_or(border)).sum::<f64>()) / 5.0
                            }
                        }
                    })
                    .collect()
            })
            .collect()
    }

    pub fn values(&self, world: &World) -> Result<Vec<Vec<f64>>, String> {
        world
            .cells
            .iter()
            .map(|row| {
                row.iter()
                    .map(|cell| {
                        cell.properties
                            .get(&self.property)
                            .copied()
                            .ok_or_else(|| format!("A cell has no {}", self.property))
                    })
                    .collect()
            })
            .collect()
    }

    pub fn world(&self, type_id: u8, grid: &[Vec<f64>]) -> World {
        World {
            cells: grid
                .iter()
                .map(|row| {
                    row.iter()
                        .map(|&value| ObjectState {
                            type_id,
                            properties: BTreeMap::from([(self.property.clone(), value)]),
                        })
                        .collect()
                })
                .collect(),
            agents: vec![],
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::simulation::SimulationRequest;

    #[test]
    fn diffusion_and_a_sandpile_are_read_from_what_they_do() {
        let diffusion: SimulationRequest =
            serde_json::from_str(include_str!("../examples/diffusion.json")).unwrap();
        let rule = ValueRule::read(&diffusion.automaton).unwrap();
        assert_eq!(
            (rule.family, rule.property.as_str(), rule.border),
            (ValueFamily::Diffusion, "temperature", None)
        );

        let sandpile: SimulationRequest =
            serde_json::from_value(serde_json::json!({
                "automaton":{
                    "name":"Grămezi",
                    "object_types":[{"id":0,"name":"g","properties":{"boabe":{"default_value":0,"min_value":0,"max_value":1000,"integer_only":true}}}],
                    "neighborhood":{"offsets":[[-1,0],[1,0],[0,-1],[0,1]]},
                    "boundary":{"kind":"fixed","state":{"type_id":0,"properties":{"boabe":0}}},
                    "rules":[{"target":"cell","condition":{"kind":"compare","args":{
                        "left":{"kind":"property","args":"boabe"},"operator":{"kind":"greater_or_equal"},"right":{"kind":"constant","args":4}
                    }},"probability":1,"actions":[
                        {"kind":"set_property","property":"boabe","value":{"kind":"subtract","args":[{"kind":"property","args":"boabe"},{"kind":"constant","args":4}]}},
                        {"kind":"add_neighbor_property","offset":[-1,0],"property":"boabe","value":{"kind":"constant","args":1}},
                        {"kind":"add_neighbor_property","offset":[1,0],"property":"boabe","value":{"kind":"constant","args":1}},
                        {"kind":"add_neighbor_property","offset":[0,-1],"property":"boabe","value":{"kind":"constant","args":1}},
                        {"kind":"add_neighbor_property","offset":[0,1],"property":"boabe","value":{"kind":"constant","args":1}}
                    ]}]
                },
                "initial_world":{"cells":[[{"type_id":0,"properties":{"boabe":0}}]],"agents":[]},
                "generations":0,"seed":1,"save_history":false
            }))
            .unwrap();
        let rule = ValueRule::read(&sandpile.automaton).unwrap();
        assert_eq!(
            (rule.family, rule.border),
            (ValueFamily::Sandpile, Some(0.0))
        );
        assert_eq!(
            rule.next(&[vec![4.0, 0.0], vec![9.0, 3.0]]),
            vec![vec![1.0, 1.0], vec![6.0, 4.0]]
        );

        let mut other = sandpile.automaton.clone();
        let mut rules = serde_json::to_value(&other.rules).unwrap();
        rules[0]["actions"][0]["value"]["args"][1]["args"] = serde_json::json!(3);
        other.rules = serde_json::from_value(rules).unwrap();
        assert!(ValueRule::read(&other).is_err());
        let life: SimulationRequest =
            serde_json::from_str(include_str!("../examples/game-of-life.json")).unwrap();
        assert!(ValueRule::read(&life.automaton).is_err());
    }
}
