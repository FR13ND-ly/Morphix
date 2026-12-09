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
        world::World,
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
        let mut columns_supplied = false;
        let mut arguments = env::args().skip(1);
        while let Some(argument) = arguments.next() {
            if argument == "--help" || argument == "-h" {
                println!(
                    "Export generations using the Morphix simulator.\n\
                     Options: --automaton game-of-life|diffusion|rule-30|rule-30-center --output PATH \
                     --simulations 200 --steps 50 --rows 20 --columns 20 --seed 42\n\
                     rule-30 uses one row (64 columns unless given); rule-30-center exports the \
                     center column grown from one live cell for --steps generations.\n\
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
                        "--columns" => {
                            options.columns = number;
                            columns_supplied = true;
                        }
                        _ => unreachable!(),
                    }
                }
            }
        }
        if options.automaton.starts_with("rule-30") {
            options.rows = 1;
            if !columns_supplied {
                options.columns = 64;
            }
        }
        if !output_supplied && options.automaton != "game-of-life" {
            options.output = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join(format!("../experiments/data/{}.jsonl", options.automaton));
        }
        options.validate()?;
        Ok(Some(options))
    }

    fn validate(&self) -> Result<(), String> {
        if !matches!(
            self.automaton.as_str(),
            "game-of-life" | "diffusion" | "rule-30" | "rule-30-center"
        ) {
            return Err(
                "Automaton must be game-of-life, diffusion, rule-30 or rule-30-center".to_owned(),
            );
        }
        if self.automaton == "rule-30-center" {
            // The world grows one cell per side each step, so it never reaches the border.
            if !(1..=20_000).contains(&self.steps) {
                return Err("Use 1..20000 steps for the Rule 30 center column".to_owned());
            }
            return Ok(());
        }
        if !(10..=10_000).contains(&self.simulations) {
            return Err("Use between 10 and 10000 simulations".to_owned());
        }
        let min_rows = if self.automaton == "rule-30" { 1 } else { 3 };
        if !(1..=1_000).contains(&self.steps) || self.rows < min_rows || self.columns < 3 {
            return Err(
                "Use 1..1000 steps and a grid of at least 3 by 3 (one row for Rule 30)".to_owned(),
            );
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

fn grid(world: &World) -> Vec<Vec<u8>> {
    world
        .cells
        .iter()
        .map(|row| row.iter().map(|state| state.type_id).collect())
        .collect()
}

/// Center column of Rule 30 grown from one live cell, as in the Rule 30 Prize problems.
fn export_center_column(options: &Options, writer: &mut impl Write) -> Result<(), String> {
    let example: SimulationRequest =
        serde_json::from_str(include_str!("../../examples/rule-30.json"))
            .map_err(|error| error.to_string())?;
    let width = 2 * options.steps + 1;
    let center = options.steps;
    let dead = example.automaton.object_types[0].id;
    let mut cells = vec![example.initial_world.cells[0][0].clone(); width];
    cells[center].type_id = 1;
    debug_assert_eq!(cells[0].type_id, dead);
    let initial = World {
        cells: vec![cells],
        agents: vec![],
    };
    let (mut frames, mut checkpoint) =
        simulator::run_with_checkpoint(&example.automaton, &initial, 0, options.seed, false)?;
    let mut current = frames.pop().unwrap();
    let mut values = vec![current.world.cells[0][center].type_id];
    for _ in 0..options.steps {
        (current, checkpoint) =
            simulator::continue_step(&example.automaton, &current, options.seed, checkpoint)?;
        values.push(current.world.cells[0][center].type_id);
    }
    write_json_line(
        writer,
        &json!({
            "kind": "metadata",
            "format_version": 1,
            "task": "rule_30_center_column",
            "automaton": example.automaton,
            "simulator_version": env!("CARGO_PKG_VERSION"),
            "steps": options.steps,
            "width": width,
            "initial": "one live cell in the middle of a dead row; the border is never reached",
        }),
    )?;
    write_json_line(writer, &json!({"kind": "center_column", "values": values}))
}

fn export(options: &Options, writer: &mut impl Write) -> Result<(), String> {
    options.validate()?;
    if options.automaton == "rule-30-center" {
        return export_center_column(options, writer);
    }
    let diffusion = options.automaton == "diffusion";
    let definition = match options.automaton.as_str() {
        "diffusion" => include_str!("../../examples/diffusion.json"),
        "rule-30" => include_str!("../../examples/rule-30.json"),
        _ => include_str!("../../examples/game-of-life.json"),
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
                .map(|generation| grid(&generation.world))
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

    fn rule_30(left: u8, center: u8, right: u8) -> u8 {
        left ^ (center | right)
    }

    #[test]
    fn rule_30_rows_follow_the_rule_table_with_a_dead_border() {
        let options = Options {
            automaton: "rule-30".to_owned(),
            simulations: 10,
            steps: 5,
            rows: 1,
            columns: 12,
            ..Options::default()
        };
        let mut output = Vec::new();
        export(&options, &mut output).unwrap();
        let text = String::from_utf8(output).unwrap();
        let records: Vec<serde_json::Value> = text
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(records[0]["automaton"]["name"], "Rule 30");
        for record in &records[1..] {
            let frames: Vec<Vec<Vec<u8>>> =
                serde_json::from_value(record["generations"].clone()).unwrap();
            assert_eq!(frames.len(), 6);
            for pair in frames.windows(2) {
                let row = &pair[0][0];
                for col in 0..12 {
                    let left = if col == 0 { 0 } else { row[col - 1] };
                    let right = if col == 11 { 0 } else { row[col + 1] };
                    assert_eq!(pair[1][0][col], rule_30(left, row[col], right));
                }
            }
        }
    }

    #[test]
    fn rule_30_center_column_matches_the_known_sequence() {
        let options = Options {
            automaton: "rule-30-center".to_owned(),
            steps: 200,
            rows: 1,
            ..Options::default()
        };
        let mut output = Vec::new();
        export(&options, &mut output).unwrap();
        let text = String::from_utf8(output).unwrap();
        let records: Vec<serde_json::Value> = text
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        let values: Vec<u8> = serde_json::from_value(records[1]["values"].clone()).unwrap();
        // Independent replay on an unbounded dead background.
        let mut row = vec![0u8; 2 * 200 + 3];
        row[201] = 1;
        let mut expected = vec![1u8];
        for _ in 0..200 {
            row = (0..row.len())
                .map(|i| {
                    let left = if i == 0 { 0 } else { row[i - 1] };
                    let right = row.get(i + 1).copied().unwrap_or(0);
                    rule_30(left, row[i], right)
                })
                .collect();
            expected.push(row[201]);
        }
        assert_eq!(values, expected);
        // OEIS A051023 starts 1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 0, 0, 0, 1.
        assert_eq!(&values[..14], &[1, 1, 0, 1, 1, 1, 0, 0, 1, 1, 0, 0, 0, 1]);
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
