"""Run three training seeds and compare 50-step predictions across grid sizes."""

import argparse
import hashlib
import json
import statistics
import subprocess
from pathlib import Path

from evaluate import evaluate_checkpoint
from train import ROOT, load_dataset, train
from matplotlib import pyplot as plt


def prepare_evaluation_data(args, metadata):
    paths = {"20x20": args.dataset}
    next_seed = max(10_000, metadata["base_seed"] + metadata["simulations"])
    for size, minimum_seed in ((10, 10_000), (40, 20_000)):
        seed = max(next_seed, minimum_seed)
        next_seed = seed + 200
        path = args.data_dir / f"game-of-life-{size}x{size}.jsonl"
        expected = {"rows": size, "columns": size, "steps": args.steps,
                    "simulations": 200, "base_seed": seed}
        if not path.exists():
            subprocess.run([
                "cargo", "run", "--locked", "--manifest-path", str(ROOT.parent / "backend/Cargo.toml"),
                "--bin", "export_dataset", "--", "--output", str(path),
                "--rows", str(size), "--columns", str(size), "--steps", str(args.steps),
                "--simulations", "200", "--seed", str(seed),
            ], check=True)
        generated, _, _ = load_dataset(path)
        if any(generated[key] != value for key, value in expected.items()):
            raise ValueError(f"{path} has different generation settings; choose another --data-dir")
        if generated["automaton"] != metadata["automaton"]:
            raise ValueError("All evaluation datasets must use the training automaton")
        paths[f"{size}x{size}"] = path
    return paths


def can_reuse(directory, dataset_hash, settings):
    if not (directory / "model.pt").is_file() or not (directory / "metrics.json").is_file():
        return False
    metrics = json.loads((directory / "metrics.json").read_text(encoding="utf-8"))
    return metrics["dataset_sha256"] == dataset_hash and metrics["settings"] == settings


def aggregate_results(runs):
    summary = {}
    for size in runs[0]["evaluations"]:
        summary[size] = {}
        for mode in ("one_step", "rollout_overall", "rollout_final"):
            summary[size][mode] = {}
            for metric in ("accuracy", "f1_alive", "exact_grid_accuracy"):
                values = []
                for run in runs:
                    evaluation = run["evaluations"][size]
                    if mode == "one_step":
                        values.append(evaluation["one_step"][metric])
                    else:
                        group = "overall" if mode == "rollout_overall" else "final_step"
                        values.append(evaluation["rollout"][group][metric])
                summary[size][mode][metric] = {
                    "mean": statistics.mean(values),
                    "std": statistics.stdev(values),
                    "values": values,
                }
    return summary


def save_report(args, runs, summary, dataset_hash):
    figure, axes = plt.subplots(1, 3, figsize=(13, 4), squeeze=False)
    for axis, size in zip(axes[0], ("10x10", "20x20", "40x40")):
        for run in runs:
            per_step = run["evaluations"][size]["rollout"]["per_step"]
            axis.plot([row["step"] for row in per_step],
                      [row["accuracy"] for row in per_step], label=f"Seed {run['seed']}")
        axis.set(title=size, xlabel="Pas prezis", ylabel="Acuratete pe celule", ylim=(0, 1.02))
        axis.grid(alpha=0.2)
        axis.legend()
    figure.tight_layout()
    figure.savefig(args.output / "comparison.png", dpi=160)
    plt.close(figure)

    lines = [
        "# Morphix — evaluare extinsă L11", "",
        "## Protocol", "",
        f"Trei antrenări cu seed-uri {args.seeds}, pe același dataset 20 × 20 și aceeași separare pe simulări.",
        f"Fiecare antrenare are {args.epochs} epoci, Adam cu learning rate 0.003 și batch 64.",
        "Checkpoint-ul fiecărei rulări este ales numai după loss-ul de validare.",
        "Dimensiunile 10 × 10 și 40 × 40 folosesc seed-uri în afara datasetului original; nu sunt folosite la antrenare sau alegerea parametrilor.",
        "În fiecare dataset evaluăm numai simulările marcate ca test; dataseturile implicite au câte 30.",
        f"Predicția autonomă pornește din generația 0 și folosește exclusiv propriile stări binare pentru următorii {args.steps} pași.",
        "Generațiile Rust sunt folosite numai pentru comparație. Pragul rămâne 0.5 după sigmoid.",
        "Predicția la un pas folosește generația Rust curentă și acoperă toate tranzițiile din setul de test.", "",
        "## Rulări", "",
        "| Seed antrenare | Checkpoint | Proveniență | Epoca aleasă |",
        "| --- | --- | --- | ---: |",
    ]
    for run in runs:
        source = "rulare existentă verificată" if run["reused"] else "antrenare nouă"
        lines.append(f"| {run['seed']} | `{run['checkpoint']}` | {source} | {run['best_epoch']} |")
    lines += [
        "", "## Rezultate: medie ± deviație standard", "",
        "Deviația standard este calculată pe cele trei seed-uri de antrenare (deviație de eșantion).",
        "`rollout_overall` agregă toate generațiile prezise; `rollout_final` măsoară numai ultimul pas.", "",
        "| Grilă | Evaluare | Acuratețe pe celule | F1 celule vii | Grile complet corecte |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for size in ("10x10", "20x20", "40x40"):
        for mode, metrics in summary[size].items():
            accuracy, f1, exact = (metrics[name] for name in ("accuracy", "f1_alive", "exact_grid_accuracy"))
            lines.append(f"| {size} | {mode} | {accuracy['mean']:.2%} ± {accuracy['std']:.2%} | "
                         f"{f1['mean']:.4f} ± {f1['std']:.4f} | {exact['mean']:.2%} ± {exact['std']:.2%} |")
    lines += ["", "## Erori pe traiectorii", "",
              "| Seed | Grilă | Simulări fără erori | Primul pas cu eroare |",
              "| --- | --- | ---: | --- |"]
    for run in runs:
        for size in ("10x10", "20x20", "40x40"):
            evaluation = run["evaluations"][size]
            metrics = evaluation["rollout"]
            errors = [row["first_error_step"] for row in metrics["per_simulation"] if row["first_error_step"] is not None]
            first = min(errors) if errors else "nicio eroare observată"
            lines.append(f"| {run['seed']} | {size} | {metrics['error_free_simulations']} / {evaluation['test_simulations']} | {first} |")
    lines += ["", "![Comparație pe pași](comparison.png)", "", "## Exemple vizuale", ""]
    for size in ("10x10", "20x20", "40x40"):
        lines += [f"Prima simulare de test, modelul cu seed {runs[0]['seed']}, grila {size}:", "",
                  f"![Evoluție {size}](evaluations/seed-{runs[0]['seed']}/{size}/rollout-example.png)", ""]
    lines += [
        "## Interpretare și limite", "",
        "Experimentul verifică aceeași regulă Game of Life pe mai mulți pași, dimensiuni și inițializări ale rețelei.",
        "Un rezultat perfect aici arată că regula locală a fost învățată pentru cazurile evaluate; nu demonstrează generalizarea la alte automate.",
        "Fiecare celulă vede 3 × 3 valori binare: numai 512 configurații locale sunt posibile.",
        "Seturi separate pe simulări pot conține configurații identice apărute natural. Nu am eliminat stările stabile sau ciclurile din date.",
        "Pe lumi complet moarte, F1 este definit ca 0 când numitorul este 0; acuratețea și grilele corecte trebuie citite împreună cu F1.",
        "Trei seed-uri reprezintă o verificare de consistență limitată, nu o garanție statistică pentru orice antrenare.",
        f"SHA-256 al datasetului de antrenare: `{dataset_hash}`.",
        "Setările, hash-urile dataseturilor și metricile complete pentru fiecare pas sunt în `summary.json` și în directoarele de evaluare.", "",
    ]
    (args.output / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run_experiments(args):
    if len(args.seeds) != 3 or len(set(args.seeds)) != 3:
        raise ValueError("Choose exactly three distinct training seeds")
    if any(not 0 <= seed < 2**64 for seed in args.seeds):
        raise ValueError("Training seeds must fit in u64")
    if args.epochs < 1 or args.threads < 1:
        raise ValueError("Epochs and threads must be positive")
    if args.output.exists():
        raise ValueError("Output directory already exists; choose a new --output")
    metadata, _, _ = load_dataset(args.dataset)
    if (metadata["rows"], metadata["columns"]) != (20, 20):
        raise ValueError("This experiment series expects a 20 by 20 training dataset")
    if not 1 <= args.steps <= min(metadata["steps"], 61):
        raise ValueError("Choose a positive horizon available in the training dataset and at most 61 steps")
    with args.dataset.open("rb") as source:
        dataset_hash = hashlib.file_digest(source, "sha256").hexdigest()
    paths = prepare_evaluation_data(args, metadata)
    args.output.mkdir(parents=True)
    runs = []
    for seed in args.seeds:
        settings = {"epochs": args.epochs, "batch_size": 64, "learning_rate": 0.003,
                    "seed": seed, "threads": args.threads}
        reused = can_reuse(args.reuse_from, dataset_hash, settings)
        directory = args.reuse_from if reused else args.output / f"seed-{seed}"
        if reused:
            print(f"Reusing verified training run for seed {seed}: {directory}", flush=True)
            metrics = json.loads((directory / "metrics.json").read_text(encoding="utf-8"))
        else:
            metrics = train(argparse.Namespace(dataset=args.dataset, output=directory, **settings))
        run = {"seed": seed, "reused": reused, "checkpoint": str((directory / 'model.pt').resolve()),
               "best_epoch": metrics["best_epoch"], "training_metrics": metrics, "evaluations": {}}
        for size, path in paths.items():
            run["evaluations"][size] = evaluate_checkpoint(argparse.Namespace(
                checkpoint=directory / "model.pt", dataset=path,
                output=args.output / "evaluations" / f"seed-{seed}" / size,
                steps=args.steps, threads=args.threads,
            ))
        runs.append(run)
    summary = aggregate_results(runs)
    result = {"training_dataset_sha256": dataset_hash, "seeds": args.seeds,
              "steps": args.steps, "summary": summary, "runs": runs}
    (args.output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    save_report(args, runs, summary, dataset_hash)
    print(f"Extended report: {args.output / 'report.md'}", flush=True)
    return result


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/game-of-life.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "results/extended")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--reuse-from", type=Path, default=ROOT / "results/game-of-life")
    parser.add_argument("--seeds", type=int, nargs=3, default=[42, 123, 2026])
    parser.add_argument("--steps", type=int, default=50)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--threads", type=int, default=4)
    return parser.parse_args()


if __name__ == "__main__":
    try:
        run_experiments(parse_arguments())
    except (ValueError, KeyError, OSError, StopIteration, RuntimeError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Experiment series failed: {error}") from error
