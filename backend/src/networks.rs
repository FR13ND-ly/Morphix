use std::{
    collections::HashMap,
    sync::{Arc, Mutex, OnceLock},
};

use chacha20::ChaCha12Rng;
use rand::{RngExt, SeedableRng};
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};

use crate::{
    models::{automaton::AutomatonDefinition, world::World},
    rule_code::{self, ReadRule, RuleCode},
    rule_table::{self, RuleTable},
    simulator,
    value_rule::{ValueFamily, ValueRule},
};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CatalogEntry {
    pub id: String,
    pub name: String,
    pub kind: NetworkKind,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fingerprint: Option<String>,
    #[serde(default)]
    pub missing: bool,
    #[serde(flatten)]
    pub details: Map<String, Value>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum NetworkKind {
    LifeLike,
    Elementary,
    GameOfLife,
    Table,
    Sandpile,
    Diffusion,
    #[serde(other)]
    Other,
}

#[derive(Debug)]
pub struct Signature {
    pub table: Result<Arc<RuleTable>, String>,
    pub universal: Option<ReadRule>,
    pub values: Option<ValueRule>,
}

impl Signature {
    pub fn read(automaton: &AutomatonDefinition) -> Arc<Self> {
        static CACHE: OnceLock<Mutex<HashMap<String, Arc<Signature>>>> = OnceLock::new();
        let key = serde_json::to_string(automaton).unwrap_or_default();
        let cache = CACHE.get_or_init(Default::default);
        if let Some(found) = cache.lock().unwrap().get(&key) {
            return found.clone();
        }
        let table = RuleTable::read(automaton).map(Arc::new);
        let universal = table
            .as_ref()
            .ok()
            .and_then(|table| rule_code::universal_rule(table, automaton).ok());
        let values = table
            .is_err()
            .then(|| ValueRule::read(automaton).ok())
            .flatten();
        let signature = Arc::new(Self {
            table,
            universal,
            values,
        });
        let mut cache = cache.lock().unwrap();
        if cache.len() >= 64 {
            cache.clear();
        }
        cache.insert(key, signature.clone());
        signature
    }

    pub fn fits(&self, entry: &CatalogEntry) -> bool {
        if entry.missing {
            return false;
        }
        let code = self.universal.as_ref().map(|rule| &rule.code);
        match entry.kind {
            NetworkKind::LifeLike => matches!(code, Some(RuleCode::LifeLike { .. })),
            NetworkKind::Elementary => matches!(code, Some(RuleCode::Elementary { .. })),
            NetworkKind::GameOfLife => code == Some(&RuleCode::life_like(&[3], &[2, 3])),
            NetworkKind::Table => match (&self.table, &entry.fingerprint) {
                (Ok(table), Some(fingerprint)) => &table.fingerprint() == fingerprint,
                _ => false,
            },
            NetworkKind::Sandpile => self.value_family() == Some(ValueFamily::Sandpile),
            NetworkKind::Diffusion => self.value_family() == Some(ValueFamily::Diffusion),
            NetworkKind::Other => false,
        }
    }

    fn value_family(&self) -> Option<ValueFamily> {
        self.values.as_ref().map(|rule| rule.family)
    }

    pub fn why_not(&self, entry: &CatalogEntry) -> String {
        if entry.missing {
            return "modelul nu este salvat".into();
        }
        match entry.kind {
            NetworkKind::Sandpile => {
                return "primește o singură proprietate întreagă, cu regula grămezii de nisip"
                    .into();
            }
            NetworkKind::Diffusion => {
                return "primește o singură proprietate reală, cu media celor 4 vecini".into();
            }
            _ => {}
        }
        let types = match &self.table {
            Ok(table) => table.types,
            Err(reason) => return reason.clone(),
        };
        match entry.kind {
            NetworkKind::LifeLike | NetworkKind::Elementary if types != 2 => {
                format!("primește reguli cu 2 tipuri; aceasta are {types}")
            }
            NetworkKind::LifeLike => "primește doar reguli B/S cu 8 vecini numărați la fel".into(),
            NetworkKind::Elementary => {
                "primește doar reguli cu vecinii din stânga și din dreapta".into()
            }
            NetworkKind::GameOfLife => "a învățat doar regula B3/S23".into(),
            NetworkKind::Table => "a învățat altă regulă".into(),
            _ => "nu se folosește pe această regulă".into(),
        }
    }

    pub fn trainable(&self) -> Result<&RuleTable, String> {
        self.table.as_deref().map_err(Clone::clone)
    }

    pub fn fitting(&self, catalog: Vec<CatalogEntry>) -> Vec<CatalogEntry> {
        let rank = |kind: NetworkKind| match kind {
            NetworkKind::LifeLike | NetworkKind::Elementary => 0,
            NetworkKind::Table => 1,
            _ => 2,
        };
        let mut fitting: Vec<_> = catalog.into_iter().filter(|e| self.fits(e)).collect();
        fitting.sort_by_key(|entry| rank(entry.kind));
        fitting
    }

    pub fn no_network(&self) -> String {
        if self.values.is_some() {
            return "Nicio rețea din catalog nu se potrivește acestei reguli.".to_owned();
        }
        match &self.table {
            Err(reason) => format!("Nicio rețea nu se poate folosi pentru această regulă. {reason}"),
            Ok(_) => "Nicio rețea din catalog nu se potrivește acestei reguli. Poți antrena una pentru ea.".to_owned(),
        }
    }

    pub fn label(&self, entry: &CatalogEntry) -> (Option<String>, Option<String>) {
        match (entry.kind, &self.universal, &self.table) {
            (NetworkKind::LifeLike | NetworkKind::Elementary, Some(rule), _) => {
                (Some(rule.code.name()), Some(rule.code.bits_text()))
            }
            (NetworkKind::GameOfLife, _, _) => (Some("B3/S23".to_owned()), None),
            (NetworkKind::Table, _, Ok(table)) => (Some(describe(table)), None),
            (NetworkKind::Sandpile | NetworkKind::Diffusion, _, _) => (
                self.values.as_ref().map(|rule| {
                    let what = match rule.family {
                        ValueFamily::Sandpile => "întreagă, grămada de nisip",
                        ValueFamily::Diffusion => "media cu cei 4 vecini",
                    };
                    format!("{} · {what}", rule.property)
                }),
                None,
            ),
            _ => (None, None),
        }
    }

    pub fn comparison(&self, entry: &CatalogEntry) -> &'static str {
        match (entry.kind, &self.table) {
            (NetworkKind::Table, Ok(table)) if !table.deterministic() => "proportions",
            (NetworkKind::Sandpile | NetworkKind::Diffusion, _) => "values",
            _ => "cells",
        }
    }

    pub fn input(
        &self,
        entry: &CatalogEntry,
        automaton: &AutomatonDefinition,
        world: &World,
    ) -> Result<(Value, Value), String> {
        match entry.kind {
            NetworkKind::LifeLike | NetworkKind::Elementary | NetworkKind::GameOfLife => {
                let rule = self.universal.as_ref().ok_or("No universal rule")?;
                let border = (!rule.wrap).then_some(0);
                Ok((json!(rule_code::bits(world, rule.alive)), json!(border)))
            }
            NetworkKind::Table => Ok((
                json!(rule_table::to_indices(automaton, world)?),
                json!(rule_table::border(automaton)?),
            )),
            NetworkKind::Sandpile | NetworkKind::Diffusion => {
                let rule = self.values.as_ref().ok_or("No value rule")?;
                Ok((json!(rule.values(world)?), json!(rule.border)))
            }
            NetworkKind::Other => Err("Unknown network kind".to_owned()),
        }
    }

    pub fn rule_input(&self, entry: &CatalogEntry) -> Option<RuleCode> {
        match entry.kind {
            NetworkKind::LifeLike | NetworkKind::Elementary => {
                self.universal.as_ref().map(|rule| rule.code.clone())
            }
            _ => None,
        }
    }

    pub fn decode(
        &self,
        entry: &CatalogEntry,
        automaton: &AutomatonDefinition,
        grid: &[Vec<f64>],
    ) -> Result<Vec<Vec<u8>>, String> {
        let types = automaton.object_types.len() as u8;
        let universal = self.universal.as_ref();
        grid.iter()
            .map(|row| {
                row.iter()
                    .map(|&value| {
                        if value.fract() != 0.0 || !(0.0..=255.0).contains(&value) {
                            return Err("Rețeaua a returnat o grilă incompatibilă.".to_owned());
                        }
                        Ok(value as u8)
                    })
                    .map(|value| match (entry.kind, value?) {
                        (NetworkKind::Table, value) if value < types => {
                            Ok(automaton.object_types[value as usize].id)
                        }
                        (
                            NetworkKind::LifeLike
                            | NetworkKind::Elementary
                            | NetworkKind::GameOfLife,
                            value,
                        ) if value <= 1 => {
                            let rule = universal.ok_or("No universal rule")?;
                            Ok(if value == 1 { rule.alive } else { rule.dead })
                        }
                        _ => Err("Rețeaua a returnat o grilă incompatibilă.".to_owned()),
                    })
                    .collect()
            })
            .collect()
    }
}

pub fn describe(table: &RuleTable) -> String {
    let count = table.neighborhoods().to_string();
    let mut grouped = String::new();
    for (index, digit) in count.chars().enumerate() {
        if index > 0 && (count.len() - index).is_multiple_of(3) {
            grouped.push('.');
        }
        grouped.push(digit);
    }
    let n = table.neighborhoods();
    let of = if (1..=19).contains(&(n % 100)) {
        ""
    } else {
        "de "
    };
    let chance = if table.deterministic() {
        ""
    } else {
        " · cu probabilități"
    };
    format!(
        "{} tipuri · {} vecini · {grouped} {of}vecinătăți{chance}",
        table.types,
        table.positions.len() - 1
    )
}

pub fn training_shape(table: &RuleTable) -> (usize, usize) {
    let ((height, _), _) = table.window();
    if height == 1 { (1, 64) } else { (16, 16) }
}

pub fn training_frames(
    automaton: &AutomatonDefinition,
    table: &RuleTable,
    simulations: usize,
    steps: usize,
    (rows, columns): (usize, usize),
    seed: u64,
) -> Result<Vec<Vec<Vec<Vec<u8>>>>, String> {
    let mut rng = ChaCha12Rng::seed_from_u64(seed);
    (0..simulations)
        .map(|simulation| {
            let weights: Vec<f64> = (0..table.types)
                .map(|_| -(1.0 - rng.random::<f64>()).ln())
                .collect();
            let total: f64 = weights.iter().sum();
            let grid: Vec<Vec<u8>> = (0..rows)
                .map(|_| {
                    (0..columns)
                        .map(|_| {
                            let mut pick = rng.random::<f64>() * total;
                            for (index, weight) in weights.iter().enumerate() {
                                if pick < *weight {
                                    return index as u8;
                                }
                                pick -= weight;
                            }
                            (table.types - 1) as u8
                        })
                        .collect()
                })
                .collect();
            let world = rule_table::to_world(automaton, &grid);
            let frames = simulator::run(automaton, &world, steps, seed + simulation as u64, true)?;
            frames
                .iter()
                .map(|frame| rule_table::to_indices(automaton, &frame.world))
                .collect()
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn entry(id: &str, kind: NetworkKind, fingerprint: Option<String>) -> CatalogEntry {
        CatalogEntry {
            id: id.to_owned(),
            name: id.to_owned(),
            kind,
            fingerprint,
            missing: false,
            details: Map::new(),
        }
    }

    #[test]
    fn game_of_life_fits_the_universal_network_first_then_the_first_l11_one() {
        let automaton = RuleCode::life_like(&[3], &[2, 3]).automaton();
        let signature = Signature::read(&automaton);
        let table = signature.table.as_ref().unwrap().fingerprint();
        let catalog = vec![
            entry("gol", NetworkKind::GameOfLife, None),
            entry("elementary", NetworkKind::Elementary, None),
            entry("table", NetworkKind::Table, Some(table)),
            entry("life", NetworkKind::LifeLike, None),
            entry("other-table", NetworkKind::Table, Some("x".into())),
        ];
        let ids: Vec<_> = signature
            .fitting(catalog)
            .into_iter()
            .map(|e| e.id)
            .collect();
        assert_eq!(ids, ["life", "table", "gol"]);
        let highlife = Signature::read(&RuleCode::life_like(&[3, 6], &[2, 3]).automaton());
        assert!(!highlife.fits(&entry("gol", NetworkKind::GameOfLife, None)));
    }

    #[test]
    fn networks_get_bits_or_type_indices_and_answer_in_type_ids() {
        let automaton = RuleCode::life_like(&[3], &[2, 3]).automaton();
        let signature = Signature::read(&automaton);
        let world = rule_table::to_world(&automaton, &[vec![0, 1], vec![1, 0]]);
        let life = entry("life", NetworkKind::LifeLike, None);
        assert_eq!(
            signature.input(&life, &automaton, &world).unwrap(),
            (json!([[0, 1], [1, 0]]), json!(0))
        );
        assert_eq!(
            signature
                .decode(&life, &automaton, &[vec![1.0, 0.0]])
                .unwrap(),
            vec![vec![1, 0]]
        );
        assert!(signature.decode(&life, &automaton, &[vec![2.0]]).is_err());
        assert!(signature.decode(&life, &automaton, &[vec![0.5]]).is_err());
        assert_eq!(signature.label(&life).0.as_deref(), Some("B3/S23"));
        assert_eq!(signature.comparison(&life), "cells");
    }

    #[test]
    fn training_frames_come_from_the_simulator() {
        let automaton = RuleCode::Elementary { code: 30 }.automaton();
        let signature = Signature::read(&automaton);
        let table = signature.trainable().unwrap();
        let frames = training_frames(&automaton, table, 3, 4, training_shape(table), 9).unwrap();
        assert_eq!((frames[0][0].len(), frames[0][0][0].len()), (1, 64));
        assert_eq!(frames.len(), 3);
        for simulation in &frames {
            assert_eq!(simulation.len(), 5);
            for pair in simulation.windows(2) {
                assert_eq!(table.step(&pair[0], Some(0), |_| true), pair[1]);
            }
        }
        assert!(describe(table) == "2 tipuri · 2 vecini · 8 vecinătăți");
    }

    #[test]
    fn diffusion_fits_the_regression_network_only() {
        let diffusion: crate::models::simulation::SimulationRequest =
            serde_json::from_str(include_str!("../examples/diffusion.json")).unwrap();
        let signature = Signature::read(&diffusion.automaton);
        let regression = entry("diffusion", NetworkKind::Diffusion, None);
        assert!(signature.fits(&regression));
        assert!(!signature.fits(&entry("sandpile", NetworkKind::Sandpile, None)));
        assert!(!signature.fits(&entry("life", NetworkKind::LifeLike, None)));
        assert_eq!(signature.comparison(&regression), "values");
        let (grid, border) = signature
            .input(&regression, &diffusion.automaton, &diffusion.initial_world)
            .unwrap();
        assert_eq!(border, Value::Null);
        assert_eq!(
            grid.as_array().unwrap().len(),
            diffusion.initial_world.height()
        );
    }
}
