use std::{
    collections::BTreeMap,
    env,
    fs::{self, OpenOptions},
    io::{BufWriter, Write},
    path::PathBuf,
    process::ExitCode,
};

use backend::{
    models::{
        interpretation::{CellInitialization, Initialization, PropertyRange},
        simulation::SimulationRequest,
    },
    simulator, world_initializer,
};
use chacha20::ChaCha12Rng;
use rand::{SeedableRng, seq::SliceRandom};
use serde_json::json;

const DENSITIES: [f64; 5] = [0.1, 0.2, 0.3, 0.4, 0.5];

struct Options {
    automaton: String,
    output: PathBuf,
    simulations: usize,
    steps: usize,
    rows: usize,
    columns: usize,
    seed: u64,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            automaton: "game-of-life".to_owned(),
            output: PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../experiments/data/game-of-life.jsonl"),
            simulations: 200,
            steps: 50,
            rows: 20,
            columns: 20,
            seed: 42,
        }
    }
}

impl Options {
    fn parse() -> Result<Option<Self>, String> {
        let mut options = Self::default();
        let mut output_supplied = false;
        let mut arguments = env::args().skip(1);
        while let Some(argument) = arguments.next() {
            if argument == "--help" || argument == "-h" {
                println!(
                    "Export generations using the Morphix simulator.\n\
                     Options: --automaton game-of-life|diffusion --output PATH --simulations 200 --steps 50 \
                     --rows 20 --columns 20 --seed 42\n\
                     The output file must not already exist."
                );
                return Ok(None);
            }
            if !matches!(
                argument.as_str(),
                "--automaton"
                    | "--output"
                    | "--simulations"
                    | "--steps"
                    | "--rows"
                    | "--columns"
                    | "--seed"
            ) {
                return Err(format!("Unknown option: {argument}"));
            }
            let value = arguments
                .next()
                .ok_or_else(|| format!("Missing value for {argument}"))?;
            match argument.as_str() {
                "--automaton" => options.automaton = value,
                "--output" => {
                    options.output = PathBuf::from(value);
                    output_supplied = true;
                }
                "--seed" => {
                    options.seed = value.parse().map_err(|_| "Invalid seed".to_owned())?;
                }
                _ => {
                    let number = value
                        .parse()
                        .map_err(|_| format!("Invalid integer for {argument}"))?;
                    match argument.as_str() {
                        "--simulations" => options.simulations = number,
                        "--steps" => options.steps = number,
                        "--rows" => options.rows = number,
                        "--columns" => options.columns = number,
                        _ => unreachable!(),
                    }
                }
            }
        }
        if !output_supplied && options.automaton == "diffusion" {
            options.output = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../experiments/data/diffusion.jsonl");
        }
        options.validate()?;
        Ok(Some(options))
    }

    fn validate(&self) -> Result<(), String> {
        if !matches!(self.automaton.as_str(), "game-of-life" | "diffusion") {
            return Err("Automaton must be game-of-life or diffusion".to_owned());
        }
        if !(10..=10_000).contains(&self.simulations) {
            return Err("Use between 10 and 10000 simulations".to_owned());
        }
        if !(1..=1_000).contains(&self.steps) || self.rows < 3 || self.columns < 3 {
            return Err("Use 1..1000 steps and a grid of at least 3 by 3".to_owned());
        }
        let history_units = self
            .rows
            .checked_mul(self.columns)
            .and_then(|cells| cells.checked_mul(self.steps + 1))
            .and_then(|units| units.checked_mul(if self.automaton == "diffusion" { 2 } else { 1 }));
        if history_units.is_none_or(|units| units > 100_000) {
            return Err(
                "One simulation must fit within 100000 saved state/property units".to_owned(),
            );
        }
        self.seed
            .checked_add(self.simulations as u64 - 1)
            .ok_or_else(|| "Seeds would overflow u64".to_owned())?;
        Ok(())
    }
}

fn assign_splits(simulations: usize, seed: u64) -> Vec<&'static str> {
    let mut ids: Vec<_> = (0..simulations).collect();
    ids.shuffle(&mut ChaCha12Rng::seed_from_u64(seed));
    let train_count = simulations * 70 / 100;
    let validation_count = simulations * 15 / 100;
    let mut splits = vec!["test"; simulations];
    for &id in &ids[..train_count] {
        splits[id] = "train";
    }
    for &id in &ids[train_count..train_count + validation_count] {
        splits[id] = "validation";
    }
    splits
}

fn write_json_line(writer: &mut impl Write, value: &serde_json::Value) -> Result<(), String> {
    serde_json::to_writer(&mut *writer, value).map_err(|error| error.to_string())?;
    writer.write_all(b"\n").map_err(|error| error.to_string())
}

fn export(options: &Options, writer: &mut impl Write) -> Result<(), String> {
    options.validate()?;
    let diffusion = options.automaton == "diffusion";
    let definition = if diffusion {
        include_str!("../../examples/diffusion.json")
    } else {
        include_str!("../../examples/game-of-life.json")
    };
    let example: SimulationRequest =
        serde_json::from_str(definition).map_err(|error| error.to_string())?;
    let splits = assign_splits(options.simulations, options.seed);
    let mut metadata = json!({
        "kind": "metadata",
        "format_version": 1,
        "task": "next_generation",
        "automaton": example.automaton,
        "simulator_version": env!("CARGO_PKG_VERSION"),
        "rows": options.rows,
        "columns": options.columns,
        "simulations": options.simulations,
        "steps": options.steps,
        "pairs": options.simulations * options.steps,
        "base_seed": options.seed,
        "densities": DENSITIES,
        "split_method": "shuffle_simulation_ids_70_15_15",
        "split_counts": {
            "train": splits.iter().filter(|&&split| split == "train").count(),
            "validation": splits.iter().filter(|&&split| split == "validation").count(),
            "test": splits.iter().filter(|&&split| split == "test").count(),
        },
    });
    if diffusion {
        metadata["task"] = json!("next_generation_regression");
        metadata["property"] = json!("temperature");
        metadata["value_range"] = json!([0, 100]);
        metadata["initializations"] = json!({
            "random": {"range": [0, 100]},
            "hotspots": {"cold_weight": 9, "cold_range": [0, 0], "hot_weight": 1, "hot_range": [50, 100]},
        });
        metadata.as_object_mut().unwrap().remove("densities");
    }
    write_json_line(writer, &metadata)?;

    for (id, split) in splits.iter().enumerate() {
        let seed = options.seed + id as u64;
        let density = DENSITIES[id % DENSITIES.len()];
        let initialization = if diffusion {
            let group = |weight, min, max| CellInitialization {
                type_id: 0,
                weight,
                properties: BTreeMap::from([(
                    "temperature".to_owned(),
                    PropertyRange { min, max },
                )]),
            };
            Initialization::Random {
                cells: if id % 2 == 0 {
                    vec![group(1.0, 0.0, 100.0)]
                } else {
                    vec![group(9.0, 0.0, 0.0), group(1.0, 50.0, 100.0)]
                },
                agents: vec![],
            }
        } else {
            Initialization::Random {
                cells: vec![
                    CellInitialization {
                        type_id: 0,
                        weight: 1.0 - density,
                        properties: BTreeMap::new(),
                    },
                    CellInitialization {
                        type_id: 1,
                        weight: density,
                        properties: BTreeMap::new(),
                    },
                ],
                agents: vec![],
            }
        };
        let initial = world_initializer::generate(
            &example.automaton,
            &initialization,
            options.rows,
            options.columns,
            seed,
        )?;
        let history = simulator::run(&example.automaton, &initial, options.steps, seed, true)?;
        let generations = if diffusion {
            let values: Vec<Vec<Vec<f64>>> = history
                .iter()
                .map(|generation| {
                    generation
                        .world
                        .cells
                        .iter()
                        .map(|row| {
                            row.iter()
                                .map(|state| state.properties["temperature"])
                                .collect()
                        })
                        .collect()
                })
                .collect();
            json!(values)
        } else {
            let values: Vec<Vec<Vec<u8>>> = history
                .iter()
                .map(|generation| {
                    generation
                        .world
                        .cells
                        .iter()
                        .map(|row| row.iter().map(|state| state.type_id).collect())
                        .collect()
                })
                .collect();
            json!(values)
        };
        let mut record = json!({
            "kind": "simulation",
            "simulation_id": id,
            "seed": seed,
            "split": split,
            "initial_density": density,
            "generations": generations,
        });
        if diffusion {
            record.as_object_mut().unwrap().remove("initial_density");
            record["initialization"] = json!(if id % 2 == 0 { "random" } else { "hotspots" });
        }
        write_json_line(writer, &record)?;
    }
    Ok(())
}

fn main() -> ExitCode {
    let result = (|| {
        let Some(options) = Options::parse()? else {
            return Ok(());
        };
        if let Some(parent) = options
            .output
            .parent()
            .filter(|path| !path.as_os_str().is_empty())
        {
            fs::create_dir_all(parent).map_err(|error| error.to_string())?;
        }
        let file = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&options.output)
            .map_err(|error| format!("{}: {error}", options.output.display()))?;
        let mut writer = BufWriter::new(file);
        export(&options, &mut writer)?;
        writer.flush().map_err(|error| error.to_string())?;
        println!(
            "Saved {} simulations / {} transitions to {}",
            options.simulations,
            options.simulations * options.steps,
            options.output.display()
        );
        Ok::<(), String>(())
    })();
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("Dataset export failed: {error}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn diffusion_labels_use_wrapped_neighbors_and_preserve_mean_temperature() {
        let options = Options {
            automaton: "diffusion".to_owned(),
            simulations: 10,
            steps: 3,
            rows: 5,
            columns: 6,
            ..Options::default()
        };
        let mut output = Vec::new();
        export(&options, &mut output).unwrap();
        let text = String::from_utf8(output).unwrap();
        let records: Vec<serde_json::Value> = text
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(records[0]["task"], "next_generation_regression");
        assert_eq!(records[0]["property"], "temperature");
        for record in &records[1..] {
            let frames: Vec<Vec<Vec<f64>>> =
                serde_json::from_value(record["generations"].clone()).unwrap();
            for pair in frames.windows(2) {
                for row in 0..5 {
                    for col in 0..6 {
                        let expected = (pair[0][row][col]
                            + pair[0][(row + 4) % 5][col]
                            + pair[0][(row + 1) % 5][col]
                            + pair[0][row][(col + 5) % 6]
                            + pair[0][row][(col + 1) % 6])
                            / 5.0;
                        assert!((pair[1][row][col] - expected).abs() < 1e-12);
                    }
                }
                let before: f64 = pair[0].iter().flatten().sum();
                let after: f64 = pair[1].iter().flatten().sum();
                assert!((before - after).abs() < 1e-9);
            }
        }
    }

    #[test]
    fn diffusion_budget_counts_temperature_properties() {
        let mut options = Options {
            rows: 40,
            columns: 40,
            ..Options::default()
        };
        assert!(options.validate().is_ok());
        options.automaton = "diffusion".to_owned();
        assert!(options.validate().is_err());
        options.steps = 30;
        assert!(options.validate().is_ok());
    }

    #[test]
    fn splits_are_reproducible_and_keep_the_requested_proportions() {
        let splits = assign_splits(200, 42);
        assert_eq!(splits, assign_splits(200, 42));
        assert_ne!(splits, assign_splits(200, 43));
        assert_eq!(
            splits.iter().filter(|&&split| split == "train").count(),
            140
        );
        assert_eq!(
            splits
                .iter()
                .filter(|&&split| split == "validation")
                .count(),
            30
        );
        assert_eq!(splits.iter().filter(|&&split| split == "test").count(), 30);
    }

    #[test]
    fn exported_labels_follow_game_of_life_and_repeat_with_the_same_seed() {
        let options = Options {
            simulations: 10,
            steps: 3,
            rows: 5,
            columns: 6,
            ..Options::default()
        };
        let mut first = Vec::new();
        let mut second = Vec::new();
        export(&options, &mut first).unwrap();
        export(&options, &mut second).unwrap();
        assert_eq!(first, second);
        let text = String::from_utf8(first).unwrap();
        let records: Vec<serde_json::Value> = text
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(records.len(), 11);
        assert_eq!(records[0]["pairs"], 30);
        for record in &records[1..] {
            let generations: Vec<Vec<Vec<u8>>> =
                serde_json::from_value(record["generations"].clone()).unwrap();
            assert_eq!(generations.len(), 4);
            for pair in generations.windows(2) {
                for row in 0..5 {
                    for col in 0..6 {
                        let mut neighbors = 0;
                        for dr in -1..=1 {
                            for dc in -1..=1 {
                                let r = row as isize + dr;
                                let c = col as isize + dc;
                                if (dr != 0 || dc != 0)
                                    && (0..5).contains(&r)
                                    && (0..6).contains(&c)
                                {
                                    neighbors += pair[0][r as usize][c as usize];
                                }
                            }
                        }
                        let alive = neighbors == 3 || (neighbors == 2 && pair[0][row][col] == 1);
                        assert_eq!(pair[1][row][col], u8::from(alive));
                    }
                }
            }
        }
    }

    #[test]
    fn invalid_budgets_and_seed_overflow_are_rejected() {
        let mut options = Options::default();
        options.steps = 0;
        assert!(options.validate().is_err());
        options.steps = 1000;
        assert!(options.validate().is_err());
        options.steps = 50;
        options.seed = u64::MAX;
        assert!(options.validate().is_err());
        options.seed = 42;
        options.rows = usize::MAX;
        assert!(options.validate().is_err());
    }
}
