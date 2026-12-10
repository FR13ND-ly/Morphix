use serde::Serialize;
use serde_json::json;

use crate::{
    models::{automaton::AutomatonDefinition, world::World},
    rule_table::{self, RuleTable},
};

#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize)]
#[serde(tag = "family", rename_all = "kebab-case")]
pub enum RuleCode {
    LifeLike { birth: Vec<u8>, survival: Vec<u8> },
    Elementary { code: u8 },
}

pub const FAMOUS_LIFE_LIKE: [(&[u8], &[u8]); 8] = [
    (&[3], &[2, 3]),                      // Game of Life
    (&[3, 6], &[2, 3]),                   // HighLife
    (&[2], &[]),                          // Seeds
    (&[3, 6, 7, 8], &[3, 4, 6, 7, 8]),    // Day & Night
    (&[3], &[1, 2, 3, 4, 5]),             // Maze
    (&[1, 3, 5, 7], &[1, 3, 5, 7]),       // Replicator
    (&[3], &[0, 1, 2, 3, 4, 5, 6, 7, 8]), // Life without death
    (&[3, 6], &[1, 2, 5]),                // 2x2
];
pub const FAMOUS_ELEMENTARY: [u8; 6] = [30, 54, 90, 110, 150, 184];

impl RuleCode {
    pub fn life_like(birth: &[u8], survival: &[u8]) -> Self {
        let set = |counts: &[u8]| (0..=8).filter(|k| counts.contains(k)).collect();
        Self::LifeLike {
            birth: set(birth),
            survival: set(survival),
        }
    }

    pub fn famous(&self) -> bool {
        match self {
            Self::LifeLike { birth, survival } => FAMOUS_LIFE_LIKE
                .iter()
                .any(|(b, s)| b == birth && s == survival),
            Self::Elementary { code } => FAMOUS_ELEMENTARY.contains(code),
        }
    }

    pub fn name(&self) -> String {
        match self {
            Self::LifeLike { birth, survival } => {
                let digits = |counts: &[u8]| counts.iter().map(u8::to_string).collect::<String>();
                format!("B{}/S{}", digits(birth), digits(survival))
            }
            Self::Elementary { code } => format!("Rule {code}"),
        }
    }

    pub fn bits_text(&self) -> String {
        match self {
            Self::LifeLike { birth, survival } => {
                let row = |counts: &[u8]| {
                    (0..=8)
                        .map(|k| if counts.contains(&k) { '1' } else { '0' })
                        .collect::<String>()
                };
                format!("{} {}", row(birth), row(survival))
            }
            Self::Elementary { code } => format!("{code:08b}"),
        }
    }

    pub fn next(&self, grid: &[Vec<u8>]) -> Vec<Vec<u8>> {
        let rows = grid.len() as isize;
        let at = |row: isize, col: isize| {
            if row < 0 || row >= rows || col < 0 {
                return 0;
            }
            grid[row as usize].get(col as usize).copied().unwrap_or(0)
        };
        grid.iter()
            .enumerate()
            .map(|(row, cells)| {
                let row = row as isize;
                (0..cells.len() as isize)
                    .map(|col| match self {
                        Self::LifeLike { birth, survival } => {
                            let count = (-1..=1)
                                .flat_map(|dr| (-1..=1).map(move |dc| (dr, dc)))
                                .filter(|&(dr, dc)| (dr, dc) != (0, 0))
                                .map(|(dr, dc)| at(row + dr, col + dc))
                                .sum::<u8>();
                            let keep = if at(row, col) == 1 { survival } else { birth };
                            u8::from(keep.contains(&count))
                        }
                        Self::Elementary { code } => {
                            let pattern =
                                at(row, col - 1) * 4 + at(row, col) * 2 + at(row, col + 1);
                            (code >> pattern) & 1
                        }
                    })
                    .collect()
            })
            .collect()
    }

    pub fn automaton(&self) -> AutomatonDefinition {
        let set_type = |type_id: u8| json!([{ "kind": "set_type", "type_id": type_id }]);
        let count_is = |k: u8| {
            json!({ "kind": "compare", "args": {
                "left": { "kind": "count_neighbors", "args": { "type_id": 1 } },
                "operator": { "kind": "equal" },
                "right": { "kind": "constant", "args": k },
            }})
        };
        let (offsets, rules) = match self {
            Self::LifeLike { birth, survival } => {
                let mut rules = Vec::new();
                if !birth.is_empty() {
                    let counts: Vec<_> = birth.iter().map(|&k| count_is(k)).collect();
                    rules.push(json!({
                        "target": "cell",
                        "condition": { "kind": "all", "args": [
                            { "kind": "type_is", "args": 0 },
                            { "kind": "any", "args": counts },
                        ]},
                        "probability": 1.0,
                        "actions": set_type(1),
                    }));
                }
                let deaths: Vec<_> = (0..=8)
                    .filter(|k| !survival.contains(k))
                    .map(count_is)
                    .collect();
                if !deaths.is_empty() {
                    rules.push(json!({
                        "target": "cell",
                        "condition": { "kind": "all", "args": [
                            { "kind": "type_is", "args": 1 },
                            { "kind": "any", "args": deaths },
                        ]},
                        "probability": 1.0,
                        "actions": set_type(0),
                    }));
                }
                let offsets: Vec<_> = (-1..=1)
                    .flat_map(|dr| (-1..=1).map(move |dc| [dr, dc]))
                    .filter(|&offset| offset != [0, 0])
                    .collect();
                (offsets, rules)
            }
            Self::Elementary { code } => {
                let neighbor = |dc: i32, type_id: u8| json!({ "kind": "neighbor_type_is", "args": { "offset": [0, dc], "type_id": type_id } });
                let rules = (0..8u8)
                    .filter(|pattern| (code >> pattern) & 1 != (pattern >> 1) & 1)
                    .map(|pattern| {
                        json!({
                            "target": "cell",
                            "condition": { "kind": "all", "args": [
                                neighbor(-1, (pattern >> 2) & 1),
                                { "kind": "type_is", "args": (pattern >> 1) & 1 },
                                neighbor(1, pattern & 1),
                            ]},
                            "probability": 1.0,
                            "actions": set_type((code >> pattern) & 1),
                        })
                    })
                    .collect();
                (vec![[0, -1], [0, 1]], rules)
            }
        };
        serde_json::from_value(json!({
            "name": self.name(),
            "object_types": [
                { "id": 0, "name": "dead", "properties": {} },
                { "id": 1, "name": "alive", "properties": {} },
            ],
            "neighborhood": { "offsets": offsets },
            "boundary": { "kind": "fixed", "state": { "type_id": 0, "properties": {} } },
            "rules": rules,
        }))
        .expect("generated definitions are valid")
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReadRule {
    pub code: RuleCode,
    pub alive: u8,
    pub dead: u8,
    pub wrap: bool,
}

const OUTSIDE: &str = "Rețelele universale primesc reguli cu două tipuri de celule, fără proprietăți, fără agenți și fără probabilități: reguli de tip Game of Life (B/S, cu 8 vecini) sau reguli elementare (vecinii din stânga și din dreapta, ca Rule 30).";

pub fn read_rule(automaton: &AutomatonDefinition, world: &World) -> Result<ReadRule, String> {
    if !world.agents.is_empty() {
        return Err(OUTSIDE.to_owned());
    }
    let table = RuleTable::read(automaton).map_err(|_| OUTSIDE.to_owned())?;
    universal_rule(&table, automaton)
}

pub fn universal_rule(
    table: &RuleTable,
    automaton: &AutomatonDefinition,
) -> Result<ReadRule, String> {
    let outside = || OUTSIDE.to_owned();
    if table.types != 2 || !table.deterministic() {
        return Err(outside());
    }
    let border = rule_table::border(automaton)?;
    let dead_index = border.unwrap_or(0);
    let id = |index: u8| automaton.object_types[index as usize].id;
    let (dead, alive) = (id(dead_index), id(1 - dead_index));
    let bit = |digit: u8| u8::from(digit != dead_index);
    let mut moore: Vec<(i32, i32)> = (-1..=1)
        .flat_map(|dr| (-1..=1).map(move |dc| (dr, dc)))
        .collect();
    moore.retain(|&offset| offset != (0, 0));
    moore.insert(0, (0, 0));
    let code = if table.positions == moore {
        let mut counts = [[None; 9]; 2];
        for index in 0..table.neighborhoods() {
            let digits = table.digits(index);
            let center = bit(digits[0]) as usize;
            let count = digits[1..].iter().map(|&d| bit(d) as usize).sum::<usize>();
            let next = bit(table.next[index]);
            match counts[center][count] {
                None => counts[center][count] = Some(next),
                Some(seen) if seen != next => return Err(outside()),
                Some(_) => {}
            }
        }
        let set = |center: usize| {
            (0..9u8)
                .filter(|&k| counts[center][k as usize] == Some(1))
                .collect::<Vec<_>>()
        };
        RuleCode::life_like(&set(0), &set(1))
    } else if table.positions == [(0, 0), (0, -1), (0, 1)] {
        let mut code = 0u8;
        for index in 0..table.neighborhoods() {
            let digits = table.digits(index);
            let pattern = bit(digits[1]) * 4 + bit(digits[0]) * 2 + bit(digits[2]);
            code |= bit(table.next[index]) << pattern;
        }
        RuleCode::Elementary { code }
    } else {
        return Err(outside());
    };
    Ok(ReadRule {
        code,
        alive,
        dead,
        wrap: border.is_none(),
    })
}

pub fn bits(world: &World, alive: u8) -> Vec<Vec<u8>> {
    world
        .cells
        .iter()
        .map(|row| {
            row.iter()
                .map(|cell| u8::from(cell.type_id == alive))
                .collect()
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use chacha20::ChaCha12Rng;
    use rand::{RngExt, SeedableRng};

    use super::*;
    use crate::{models::state::ObjectState, simulator};

    fn random_grid(rng: &mut ChaCha12Rng, rows: usize, columns: usize) -> Vec<Vec<u8>> {
        (0..rows)
            .map(|_| {
                (0..columns)
                    .map(|_| u8::from(rng.random_bool(0.4)))
                    .collect()
            })
            .collect()
    }

    fn simulate(code: &RuleCode, grid: &[Vec<u8>]) -> Vec<Vec<u8>> {
        let automaton = code.automaton();
        let world = World {
            cells: grid
                .iter()
                .map(|row| {
                    row.iter()
                        .map(|&type_id| ObjectState {
                            type_id,
                            properties: Default::default(),
                        })
                        .collect()
                })
                .collect(),
            agents: vec![],
        };
        bits(
            &simulator::run(&automaton, &world, 1, 0, false).unwrap()[0].world,
            1,
        )
    }

    #[test]
    fn written_rules_run_in_the_simulator_like_the_bits_say() {
        let mut rng = ChaCha12Rng::seed_from_u64(3);
        for code in 0..=255u8 {
            let rule = RuleCode::Elementary { code };
            let grid = random_grid(&mut rng, 1, 20);
            assert_eq!(simulate(&rule, &grid), rule.next(&grid), "Rule {code}");
        }
        for _ in 0..200 {
            let birth: Vec<u8> = (0..9).filter(|_| rng.random_bool(0.5)).collect();
            let survival: Vec<u8> = (0..9).filter(|_| rng.random_bool(0.5)).collect();
            let rule = RuleCode::life_like(&birth, &survival);
            let grid = random_grid(&mut rng, 7, 9);
            assert_eq!(simulate(&rule, &grid), rule.next(&grid), "{}", rule.name());
        }
    }

    #[test]
    fn names_and_famous_rules() {
        assert_eq!(RuleCode::life_like(&[3], &[3, 2]).name(), "B3/S23");
        assert_eq!(RuleCode::life_like(&[2], &[]).name(), "B2/S");
        assert!(RuleCode::life_like(&[3], &[2, 3]).famous());
        assert!(!RuleCode::life_like(&[3], &[2]).famous());
        assert_eq!(RuleCode::Elementary { code: 30 }.name(), "Rule 30");
        assert_eq!(RuleCode::Elementary { code: 30 }.bits_text(), "00011110");
        assert_eq!(
            RuleCode::life_like(&[3], &[2, 3]).bits_text(),
            "000100000 001100000"
        );
        assert!(RuleCode::Elementary { code: 110 }.famous());
    }

    #[test]
    fn rule_30_reference_matches_its_table() {
        let rule = RuleCode::Elementary { code: 30 };
        let row = vec![vec![0, 0, 1, 0, 0]];
        assert_eq!(rule.next(&row), vec![vec![0, 1, 1, 1, 0]]);
    }
}
