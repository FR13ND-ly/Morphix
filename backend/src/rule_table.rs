use chacha20::ChaCha12Rng;
use rand::{RngExt, SeedableRng};
use serde::Serialize;

use crate::{
    models::{
        automaton::{AutomatonDefinition, Boundary},
        expression::Expression,
        rule::RuleTarget,
        state::ObjectState,
        world::World,
    },
    simulator,
};

pub const MAX_NEIGHBORHOODS: usize = 300_000;
pub const MAX_TYPES: usize = 8;
const PROBE_CELLS: usize = 90_000;

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct RuleTable {
    pub types: usize,
    pub positions: Vec<(i32, i32)>,
    pub next: Vec<u8>,
    pub probability: Vec<f64>,
}

impl RuleTable {
    pub fn neighborhoods(&self) -> usize {
        self.probability.len()
    }

    pub fn deterministic(&self) -> bool {
        self.probability.iter().all(|&p| p == 1.0)
    }

    pub fn digits(&self, mut index: usize) -> Vec<u8> {
        (0..self.positions.len())
            .map(|_| {
                let digit = (index % self.types) as u8;
                index /= self.types;
                digit
            })
            .collect()
    }

    pub fn index(&self, digits: &[u8]) -> usize {
        digits
            .iter()
            .rev()
            .fold(0, |index, &digit| index * self.types + digit as usize)
    }

    pub fn window(&self) -> ((usize, usize), (usize, usize)) {
        let (rows, columns) = (
            self.positions.iter().map(|p| p.0),
            self.positions.iter().map(|p| p.1),
        );
        let (top, bottom) = (rows.clone().min().unwrap(), rows.max().unwrap());
        let (left, right) = (columns.clone().min().unwrap(), columns.max().unwrap());
        (
            ((bottom - top + 1) as usize, (right - left + 1) as usize),
            ((-top) as usize, (-left) as usize),
        )
    }

    pub fn fingerprint(&self) -> String {
        let mut text = format!("{};{:?};", self.types, self.positions);
        for (next, probability) in self.next.iter().zip(&self.probability) {
            text.push_str(&format!("{next}:{probability:.9},"));
        }
        let hash = |mut state: u64| {
            for byte in text.bytes() {
                state ^= u64::from(byte);
                state = state.wrapping_mul(0x0000_0100_0000_01b3);
            }
            state
        };
        format!(
            "{:016x}{:016x}",
            hash(0xcbf2_9ce4_8422_2325),
            hash(0x6c62_272e_07bb_0142)
        )
    }

    pub fn read(automaton: &AutomatonDefinition) -> Result<Self, String> {
        let types = automaton.object_types.len();
        if automaton
            .rules
            .iter()
            .any(|rule| rule.target != RuleTarget::Cell)
        {
            return Err(
                "Regula mută agenți; o rețea pe grilă învață doar reguli locale ale celulelor."
                    .to_owned(),
            );
        }
        if automaton
            .object_types
            .iter()
            .any(|t| !t.properties.is_empty())
            || matches!(&automaton.boundary, Boundary::Fixed { state } if !state.properties.is_empty())
        {
            return Err("Celulele au proprietăți numerice, nu doar un tip.".to_owned());
        }
        if types > MAX_TYPES {
            return Err(format!(
                "Are {types} tipuri de celule; o rețea primește cel mult {MAX_TYPES}."
            ));
        }
        let mut positions: Vec<(i32, i32)> = automaton
            .neighborhood
            .offsets
            .iter()
            .copied()
            .filter(|&offset| offset != (0, 0))
            .collect();
        positions.sort_unstable();
        positions.dedup();
        positions.insert(0, (0, 0));
        let neighborhoods = types
            .checked_pow(positions.len() as u32)
            .filter(|&count| count <= MAX_NEIGHBORHOODS)
            .ok_or_else(|| {
                format!(
                    "Are {types} tipuri și {} vecini: prea multe vecinătăți ca să verificăm o rețea pe fiecare (cel mult {MAX_NEIGHBORHOODS}).",
                    positions.len() - 1
                )
            })?;
        let mut table = Self {
            types,
            positions,
            next: Vec::new(),
            probability: vec![1.0; neighborhoods],
        };

        let mut chances = Vec::new();
        for (index, rule) in automaton.rules.iter().enumerate() {
            let value = rule.probability.constant_value().ok_or_else(|| {
                "O probabilitate depinde de celulă; rețeaua învață doar probabilități fixe."
                    .to_owned()
            })?;
            if value > 0.0 && value < 1.0 {
                chances.push((index, value));
            }
        }
        let with_chances = |zero: Option<usize>| {
            let mut copy = automaton.clone();
            for &(index, _) in &chances {
                let value = if Some(index) == zero { 0.0 } else { 1.0 };
                copy.rules[index].probability = Expression::Constant(value);
            }
            copy
        };
        let always = with_chances(None);
        table.next = table.probe(&always, 0)?;
        if table.probe(&always, 1)? != table.next {
            return Err(
                "O acțiune alege la întâmplare; rețeaua învață doar probabilități pe reguli."
                    .to_owned(),
            );
        }
        for &(index, value) in &chances {
            let outcome = table.probe(&with_chances(Some(index)), 0)?;
            for (neighborhood, (fired, stayed)) in table.next.iter().zip(&outcome).enumerate() {
                if fired != stayed {
                    table.probability[neighborhood] = value;
                }
            }
        }
        table.check(automaton)?;
        Ok(table)
    }

    fn probe(&self, automaton: &AutomatonDefinition, seed: u64) -> Result<Vec<u8>, String> {
        let ((height, width), (row0, col0)) = self.window();
        let per_row = (300 / width).max(1);
        let per_world = (PROBE_CELLS / (height * width)).max(1) / per_row * per_row;
        let type_id = |index: u8| automaton.object_types[index as usize].id;
        let mut next = Vec::with_capacity(self.neighborhoods());
        for start in (0..self.neighborhoods()).step_by(per_world.max(1)) {
            let count = per_world.max(1).min(self.neighborhoods() - start);
            let rows = count.div_ceil(per_row) * height;
            let state = ObjectState {
                type_id: type_id(0),
                properties: Default::default(),
            };
            let mut cells = vec![vec![state; per_row * width]; rows];
            for offset in 0..count {
                let (top, left) = ((offset / per_row) * height, (offset % per_row) * width);
                for (digit, &(dr, dc)) in self.digits(start + offset).iter().zip(&self.positions) {
                    let row = (top + row0) as i32 + dr;
                    let col = (left + col0) as i32 + dc;
                    cells[row as usize][col as usize].type_id = type_id(*digit);
                }
            }
            let world = World {
                cells,
                agents: vec![],
            };
            let frames = simulator::run(automaton, &world, 1, seed, false)?;
            let after = &frames[0].world.cells;
            for offset in 0..count {
                let (top, left) = ((offset / per_row) * height, (offset % per_row) * width);
                let id = after[top + row0][left + col0].type_id;
                next.push(index_of(automaton, id)?);
            }
        }
        Ok(next)
    }

    fn check(&self, automaton: &AutomatonDefinition) -> Result<(), String> {
        let mut rng = ChaCha12Rng::seed_from_u64(17);
        let ((height, _), _) = self.window();
        let sizes: &[(usize, usize)] = if height == 1 {
            &[(1, 9), (1, 17), (2, 12)]
        } else {
            &[(5, 7), (9, 9), (4, 12)]
        };
        for &(rows, columns) in sizes {
            for skew in 0..4 {
                let weights: Vec<f64> = (0..self.types)
                    .map(|t| {
                        if skew == 0 || t % 4 != skew - 1 {
                            1.0
                        } else {
                            6.0
                        }
                    })
                    .collect();
                let total: f64 = weights.iter().sum();
                let grid: Vec<Vec<u8>> = (0..rows)
                    .map(|_| {
                        (0..columns)
                            .map(|_| {
                                let mut pick = rng.random::<f64>() * total;
                                let mut chosen = self.types - 1;
                                for (t, w) in weights.iter().enumerate() {
                                    if pick < *w {
                                        chosen = t;
                                        break;
                                    }
                                    pick -= w;
                                }
                                chosen as u8
                            })
                            .collect()
                    })
                    .collect();
                for seed in [1, 2] {
                    let mut current = grid.clone();
                    for _ in 0..3 {
                        let world = to_world(automaton, &current);
                        let frames = simulator::run(automaton, &world, 1, seed, false)?;
                        let after = to_indices(automaton, &frames[0].world)?;
                        for (row, cells) in after.iter().enumerate() {
                            for (col, &value) in cells.iter().enumerate() {
                                let index = self.index(&neighborhood(
                                    &current,
                                    row,
                                    col,
                                    &self.positions,
                                    border(automaton)?,
                                ));
                                let allowed = value == self.next[index]
                                    || (self.probability[index] < 1.0
                                        && value == current[row][col]);
                                if !allowed {
                                    return Err("Regula se uită și dincolo de vecinătatea declarată, deci nu are un tabel pe vecinătăți.".to_owned());
                                }
                            }
                        }
                        current = after;
                    }
                }
            }
        }
        Ok(())
    }

    pub fn step(
        &self,
        grid: &[Vec<u8>],
        border: Option<u8>,
        mut draw: impl FnMut(f64) -> bool,
    ) -> Vec<Vec<u8>> {
        (0..grid.len())
            .map(|row| {
                (0..grid[row].len())
                    .map(|col| {
                        let index =
                            self.index(&neighborhood(grid, row, col, &self.positions, border));
                        let probability = self.probability[index];
                        if probability >= 1.0 || draw(probability) {
                            self.next[index]
                        } else {
                            grid[row][col]
                        }
                    })
                    .collect()
            })
            .collect()
    }
}

pub fn neighborhood(
    grid: &[Vec<u8>],
    row: usize,
    col: usize,
    positions: &[(i32, i32)],
    border: Option<u8>,
) -> Vec<u8> {
    let (rows, columns) = (grid.len() as i32, grid[0].len() as i32);
    positions
        .iter()
        .map(|&(dr, dc)| {
            let (r, c) = (row as i32 + dr, col as i32 + dc);
            match border {
                None => grid[r.rem_euclid(rows) as usize][c.rem_euclid(columns) as usize],
                Some(edge) if r < 0 || r >= rows || c < 0 || c >= columns => edge,
                Some(_) => grid[r as usize][c as usize],
            }
        })
        .collect()
}

pub fn border(automaton: &AutomatonDefinition) -> Result<Option<u8>, String> {
    match &automaton.boundary {
        Boundary::Wrap => Ok(None),
        Boundary::Fixed { state } => index_of(automaton, state.type_id).map(Some),
    }
}

pub fn index_of(automaton: &AutomatonDefinition, type_id: u8) -> Result<u8, String> {
    automaton
        .object_types
        .iter()
        .position(|t| t.id == type_id)
        .map(|index| index as u8)
        .ok_or_else(|| format!("Unknown type {type_id}"))
}

pub fn to_indices(automaton: &AutomatonDefinition, world: &World) -> Result<Vec<Vec<u8>>, String> {
    world
        .cells
        .iter()
        .map(|row| {
            row.iter()
                .map(|cell| index_of(automaton, cell.type_id))
                .collect()
        })
        .collect()
}

pub fn to_world(automaton: &AutomatonDefinition, grid: &[Vec<u8>]) -> World {
    World {
        cells: grid
            .iter()
            .map(|row| {
                row.iter()
                    .map(|&index| ObjectState {
                        type_id: automaton.object_types[index as usize].id,
                        properties: Default::default(),
                    })
                    .collect()
            })
            .collect(),
        agents: vec![],
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rule_code::RuleCode;

    fn example(name: &str) -> AutomatonDefinition {
        let path = format!("{}/examples/{name}.json", env!("CARGO_MANIFEST_DIR"));
        let text = std::fs::read_to_string(path).unwrap();
        let value: serde_json::Value = serde_json::from_str(&text).unwrap();
        serde_json::from_value(value["automaton"].clone()).unwrap()
    }

    #[test]
    fn game_of_life_has_a_deterministic_table_with_one_entry_per_neighborhood() {
        let automaton = RuleCode::life_like(&[3], &[2, 3]).automaton();
        let table = RuleTable::read(&automaton).unwrap();
        assert_eq!((table.types, table.positions.len()), (2, 9));
        assert_eq!(table.neighborhoods(), 512);
        assert!(table.deterministic());
        for index in 0..512 {
            let digits = table.digits(index);
            assert_eq!(table.index(&digits), index);
            let alive = digits[1..].iter().filter(|&&d| d == 1).count();
            let expected = u8::from(if digits[0] == 1 {
                alive == 2 || alive == 3
            } else {
                alive == 3
            });
            assert_eq!(table.next[index], expected, "{digits:?}");
        }
        assert_eq!(
            table.fingerprint(),
            RuleTable::read(&automaton).unwrap().fingerprint()
        );
        assert_ne!(
            table.fingerprint(),
            RuleTable::read(&RuleCode::life_like(&[3, 6], &[2, 3]).automaton())
                .unwrap()
                .fingerprint()
        );
    }

    #[test]
    fn forest_fire_reads_its_probabilities() {
        let automaton = example("forest-fire");
        let table = RuleTable::read(&automaton).unwrap();
        assert!(!table.deterministic());
        let fire = index_of(&automaton, 2).unwrap();
        let tree = index_of(&automaton, 1).unwrap();
        let probabilities: std::collections::BTreeSet<String> =
            table.probability.iter().map(|p| format!("{p}")).collect();
        assert!(probabilities.len() >= 2, "{probabilities:?}");
        for index in 0..table.neighborhoods() {
            let digits = table.digits(index);
            if digits[0] == fire {
                assert_ne!(table.next[index], fire);
            }
            if digits[0] == tree && digits[1..].contains(&fire) {
                assert_eq!(table.next[index], fire);
            }
        }
    }

    #[test]
    fn the_table_steps_like_the_simulator() {
        let automaton = RuleCode::Elementary { code: 30 }.automaton();
        let table = RuleTable::read(&automaton).unwrap();
        let grid = vec![vec![0, 0, 0, 1, 0, 0, 0]];
        let expected = RuleCode::Elementary { code: 30 }.next(&grid);
        assert_eq!(table.step(&grid, Some(0), |_| true), expected);
    }

    #[test]
    fn rules_without_a_table_say_why() {
        let diffusion = RuleTable::read(&example("diffusion")).unwrap_err();
        assert!(diffusion.contains("proprietăți"), "{diffusion}");
        let ecosystem = RuleTable::read(&example("artificial-ecosystem")).unwrap_err();
        assert!(
            ecosystem.contains("agenți") || ecosystem.contains("proprietăți"),
            "{ecosystem}"
        );
    }
}
