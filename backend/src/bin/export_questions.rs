//! Question/answer dataset for Game of Life, labelled by the application's exact analyzer.
//!
//! Every record holds a random initial world and the answers that `analysis::analyze`
//! gives to the CelLab questions: state after N, stabilization, occurrence of the empty
//! configuration, number of live cells after N and cycle detection.
use std::{
    env,
    fs::{self, OpenOptions},
    io::{BufWriter, Write},
    path::PathBuf,
    process::ExitCode,
};

use backend::{
    analysis::{self, AnalysisRequest, AnalysisResponse},
    models::{
        interpretation::{CellInitialization, Initialization},
        simulation::SimulationRequest,
        state::ObjectState,
        world::World,
    },
    world_initializer,
};
use chacha20::ChaCha12Rng;
use rand::{SeedableRng, seq::SliceRandom};
use serde_json::{Value, json};

const DENSITIES: [f64; 5] = [0.1, 0.2, 0.3, 0.4, 0.5];
const ALIVE: u8 = 1;

struct Options {
    output: PathBuf,
    worlds: usize,
    rows: usize,
    columns: usize,
    horizon: usize,
    seed: u64,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            output: PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("../experiments/data/game-of-life-questions.jsonl"),
            worlds: 12_000,
            rows: 16,
            columns: 16,
            horizon: 100,
            seed: 50_000,
        }
    }
}

impl Options {
    fn parse() -> Result<Option<Self>, String> {
        let mut options = Self::default();
        let mut arguments = env::args().skip(1);
        while let Some(argument) = arguments.next() {
            if argument == "--help" || argument == "-h" {
                println!(
                    "Export Game of Life questions answered by the Morphix analyzer.\n\
                     Options: --output PATH --worlds 12000 --rows 16 --columns 16 \
                     --horizon 100 --seed 50000\n\
                     The output file must not already exist."
                );
                return Ok(None);
            }
            let value = arguments
                .next()
                .ok_or_else(|| format!("Missing value for {argument}"))?;
            match argument.as_str() {
                "--output" => options.output = PathBuf::from(value),
                "--seed" => {
                    options.seed = value.parse().map_err(|_| "Invalid seed".to_owned())?;
                }
                "--worlds" | "--rows" | "--columns" | "--horizon" => {
                    let number = value
                        .parse()
                        .map_err(|_| format!("Invalid integer for {argument}"))?;
                    match argument.as_str() {
                        "--worlds" => options.worlds = number,
                        "--rows" => options.rows = number,
                        "--columns" => options.columns = number,
                        _ => options.horizon = number,
                    }
                }
                _ => return Err(format!("Unknown option: {argument}")),
            }
        }
        options.validate()?;
        Ok(Some(options))
    }

    fn validate(&self) -> Result<(), String> {
        if !(10..=100_000).contains(&self.worlds) {
            return Err("Use between 10 and 100000 worlds".to_owned());
        }
        if !(1..=1_000).contains(&self.horizon) || self.rows < 3 || self.columns < 3 {
            return Err("Use a horizon of 1..1000 steps and a grid of at least 3 by 3".to_owned());
        }
        // The analyzer replays at most 2000000 state units.
        let units = self
            .rows
            .checked_mul(self.columns)
            .and_then(|cells| cells.checked_mul(self.horizon + 1));
        if units.is_none_or(|units| units > 2_000_000) {
            return Err("One analysis must fit within 2000000 state units".to_owned());
        }
        self.seed
            .checked_add(self.worlds as u64 - 1)
            .ok_or_else(|| "Seeds would overflow u64".to_owned())?;
        Ok(())
    }
}

fn assign_splits(count: usize, seed: u64) -> Vec<&'static str> {
    let mut ids: Vec<_> = (0..count).collect();
    ids.shuffle(&mut ChaCha12Rng::seed_from_u64(seed));
    let train_count = count * 70 / 100;
    let validation_count = count * 15 / 100;
    let mut splits = vec!["test"; count];
    for &id in &ids[..train_count] {
        splits[id] = "train";
    }
    for &id in &ids[train_count..train_count + validation_count] {
        splits[id] = "validation";
    }
    splits
}

fn grid(world: &World) -> Vec<Vec<u8>> {
    world
        .cells
        .iter()
        .map(|row| row.iter().map(|cell| cell.type_id).collect())
        .collect()
}

fn empty_world(rows: usize, columns: usize) -> World {
    World {
        cells: vec![
            vec![
                ObjectState {
                    type_id: 0,
                    properties: Default::default(),
                };
                columns
            ];
            rows
        ],
        agents: vec![],
    }
}

/// Coarse class used as a classification target; it summarizes questions 2, 3 and 5.
fn regime(result: &AnalysisResponse) -> &'static str {
    let extinct = result
        .pattern
        .as_ref()
        .is_some_and(|pattern| pattern.found_at.is_some());
    match &result.repetition {
        _ if extinct => "extinct",
        Some(repetition) if repetition.period == 1 => "still",
        Some(_) => "oscillating",
        None => "unsettled",
    }
}

fn questions(horizon: usize, result: &AnalysisResponse) -> Value {
    let cycle = result.repetition.as_ref().map(|repetition| {
        json!({
            "first_generation": repetition.first_generation,
            "period": repetition.period,
        })
    });
    json!([
        {
            "id": "state_after_n",
            "question": format!("Care este starea după {horizon} iterații?"),
            "answer": {"grid": grid(&result.world)},
        },
        {
            "id": "stable_from",
            "question": "Când ajunge sistemul într-o stare stabilă?",
            "answer": {"generation": result.stable_from},
        },
        {
            "id": "empty_occurs",
            "question": format!(
                "Apare configurația cu toate celulele moarte în generațiile 0…{horizon}?"
            ),
            "answer": {"found_at": result.pattern.as_ref().and_then(|pattern| pattern.found_at)},
        },
        {
            "id": "count_alive",
            "question": format!("Câte celule alive există după {horizon} iterații?"),
            "answer": {"count": result.cell_count},
        },
        {
            "id": "cycle",
            "question": "Intră simularea într-un ciclu?",
            "answer": {"cycle": cycle},
        },
    ])
}

fn export(options: &Options, writer: &mut impl Write) -> Result<(), String> {
    options.validate()?;
    let example: SimulationRequest =
        serde_json::from_str(include_str!("../../examples/game-of-life.json"))
            .map_err(|error| error.to_string())?;
    let splits = assign_splits(options.worlds, options.seed);
    let metadata = json!({
        "kind": "metadata",
        "format_version": 1,
        "task": "questions",
        "automaton": example.automaton,
        "simulator_version": env!("CARGO_PKG_VERSION"),
        "labels": "backend::analysis::analyze, the analyzer used by POST /simulations/{id}/analyze",
        "rows": options.rows,
        "columns": options.columns,
        "horizon": options.horizon,
        "worlds": options.worlds,
        "base_seed": options.seed,
        "densities": DENSITIES,
        "regimes": ["extinct", "still", "oscillating", "unsettled"],
        "split_method": "shuffle_world_ids_70_15_15",
        "split_counts": {
            "train": splits.iter().filter(|&&split| split == "train").count(),
            "validation": splits.iter().filter(|&&split| split == "validation").count(),
            "test": splits.iter().filter(|&&split| split == "test").count(),
        },
    });
    serde_json::to_writer(&mut *writer, &metadata).map_err(|error| error.to_string())?;
    writer.write_all(b"\n").map_err(|error| error.to_string())?;

    let target = empty_world(options.rows, options.columns);
    // Worlds are independent; threads only change speed, the output stays ordered by world ID.
    let threads = std::thread::available_parallelism()
        .map_or(1, |n| n.get())
        .min(16);
    let chunk = options.worlds.div_ceil(threads);
    let chunks: Vec<Result<Vec<String>, String>> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..options.worlds)
            .step_by(chunk)
            .map(|start| {
                let (example, splits, target) = (&example, &splits, &target);
                scope.spawn(move || {
                    (start..(start + chunk).min(options.worlds))
                        .map(|id| record(options, example, target, id, splits[id]))
                        .collect()
                })
            })
            .collect();
        handles
            .into_iter()
            .map(|handle| handle.join().expect("export thread panicked"))
            .collect()
    });
    for lines in chunks {
        for line in lines? {
            writer
                .write_all(line.as_bytes())
                .map_err(|error| error.to_string())?;
            writer
                .write_all(
                    b"
",
                )
                .map_err(|error| error.to_string())?;
        }
    }
    Ok(())
}

fn record(
    options: &Options,
    example: &SimulationRequest,
    target: &World,
    id: usize,
    split: &str,
) -> Result<String, String> {
    let seed = options.seed + id as u64;
    let density = DENSITIES[id % DENSITIES.len()];
    let initialization = Initialization::Random {
        cells: vec![
            CellInitialization {
                type_id: 0,
                weight: 1.0 - density,
                properties: Default::default(),
            },
            CellInitialization {
                type_id: ALIVE,
                weight: density,
                properties: Default::default(),
            },
        ],
        agents: vec![],
    };
    let initial_world = world_initializer::generate(
        &example.automaton,
        &initialization,
        options.rows,
        options.columns,
        seed,
    )?;
    let initial = grid(&initial_world);
    let request = SimulationRequest {
        automaton: example.automaton.clone(),
        initial_world,
        generations: 0,
        seed,
        save_history: false,
    };
    let result = analysis::analyze(
        &request,
        &AnalysisRequest {
            generation: options.horizon,
            type_id: ALIVE,
            pattern: None,
            target_world: Some(target.clone()),
            compare_prediction: false,
        },
    )?;
    if !result.repetition_search_complete || !result.deterministic {
        return Err(format!(
            "World {id}: the analyzer could not give a complete answer"
        ));
    }
    let record = json!({
        "kind": "world",
        "world_id": id,
        "seed": seed,
        "split": split,
        "density": density,
        "initial": initial,
        "initial_alive": initial.iter().flatten().filter(|&&cell| cell == ALIVE).count(),
        "regime": regime(&result),
        "questions": questions(options.horizon, &result),
    });
    serde_json::to_string(&record).map_err(|error| error.to_string())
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
            "Saved {} worlds with 5 answered questions each to {}",
            options.worlds,
            options.output.display()
        );
        Ok::<(), String>(())
    })();
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("Question export failed: {error}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn records(options: &Options) -> Vec<Value> {
        let mut output = Vec::new();
        export(options, &mut output).unwrap();
        String::from_utf8(output)
            .unwrap()
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect()
    }

    fn small() -> Options {
        Options {
            worlds: 20,
            rows: 6,
            columns: 6,
            horizon: 30,
            ..Options::default()
        }
    }

    /// Independent Game of Life with a dead exterior, used to check the analyzer labels.
    fn life_step(grid: &[Vec<u8>]) -> Vec<Vec<u8>> {
        let (rows, columns) = (grid.len() as isize, grid[0].len() as isize);
        (0..rows)
            .map(|r| {
                (0..columns)
                    .map(|c| {
                        let mut neighbors = 0;
                        for dr in -1..=1 {
                            for dc in -1..=1 {
                                let (nr, nc) = (r + dr, c + dc);
                                if (dr, dc) != (0, 0)
                                    && (0..rows).contains(&nr)
                                    && (0..columns).contains(&nc)
                                {
                                    neighbors += grid[nr as usize][nc as usize];
                                }
                            }
                        }
                        let alive = grid[r as usize][c as usize] == 1;
                        u8::from(neighbors == 3 || (alive && neighbors == 2))
                    })
                    .collect()
            })
            .collect()
    }

    #[test]
    fn answers_match_an_independent_replay() {
        let options = small();
        for record in &records(&options)[1..] {
            let mut frames: Vec<Vec<Vec<u8>>> =
                vec![serde_json::from_value(record["initial"].clone()).unwrap()];
            for _ in 0..options.horizon {
                frames.push(life_step(frames.last().unwrap()));
            }
            let answers = &record["questions"];
            let last = &frames[options.horizon];
            assert_eq!(answers[0]["answer"]["grid"], json!(last));
            let alive = last.iter().flatten().filter(|&&cell| cell == 1).count();
            assert_eq!(answers[3]["answer"]["count"], alive);
            let empty = frames
                .iter()
                .position(|frame| frame.iter().flatten().all(|&cell| cell == 0));
            assert_eq!(answers[2]["answer"]["found_at"], json!(empty));
            let repetition = (0..=options.horizon).find_map(|later| {
                (0..later)
                    .find(|&earlier| frames[earlier] == frames[later])
                    .map(|earlier| (earlier, later - earlier))
            });
            match repetition {
                Some((first, period)) => {
                    assert_eq!(answers[4]["answer"]["cycle"]["first_generation"], first);
                    assert_eq!(answers[4]["answer"]["cycle"]["period"], period);
                    let stable = (period == 1).then_some(first);
                    assert_eq!(answers[1]["answer"]["generation"], json!(stable));
                }
                None => {
                    assert!(answers[4]["answer"]["cycle"].is_null());
                    assert!(answers[1]["answer"]["generation"].is_null());
                }
            }
            let expected = match (empty, repetition) {
                (Some(_), _) => "extinct",
                (None, Some((_, 1))) => "still",
                (None, Some(_)) => "oscillating",
                (None, None) => "unsettled",
            };
            assert_eq!(record["regime"], expected);
        }
    }

    #[test]
    fn export_is_reproducible_and_splits_worlds() {
        let options = small();
        let first = records(&options);
        assert_eq!(first, records(&options));
        assert_eq!(first[0]["split_counts"]["train"], 14);
        assert_eq!(first[0]["split_counts"]["validation"], 3);
        assert_eq!(first[0]["split_counts"]["test"], 3);
        assert_eq!(first.len(), 21);
    }

    #[test]
    fn invalid_options_are_rejected() {
        let mut options = small();
        options.horizon = 0;
        assert!(options.validate().is_err());
        options.horizon = 30;
        options.rows = 300;
        options.columns = 300;
        assert!(options.validate().is_err());
        options = small();
        options.seed = u64::MAX;
        assert!(options.validate().is_err());
    }
}
