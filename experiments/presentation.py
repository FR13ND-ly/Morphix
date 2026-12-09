"""Collect the L11 results into one JSON file read by the Angular "Experimente NN" page.

Run after the experiments; it only reads datasets, metrics and saved models. The page then
works offline, without the Python service: predictions shown there were computed here.
"""

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np
import torch

from train import NextGenerationModel

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT.parent / "frontend" / "public" / "experiments" / "summary.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def first_line(path):
    with Path(path).open(encoding="utf-8") as source:
        return json.loads(next(source))


def text_grid(grid):
    return ["".join(str(int(value)) for value in row) for row in grid]


def describe_datasets(data):
    """One row per dataset, from the metadata line written by the Rust exporters."""
    rows = []
    specs = [
        ("game-of-life.jsonl", "Game of Life 20 × 20", "pas următor, salt peste k pași, NN autonom"),
        ("game-of-life-10x10.jsonl", "Game of Life 10 × 10", "test pe dimensiune nouă"),
        ("game-of-life-40x40.jsonl", "Game of Life 40 × 40", "test pe dimensiune nouă"),
        ("diffusion.jsonl", "Difuzie 20 × 20 (temperaturi)", "regresie continuă"),
        ("game-of-life-questions.jsonl", "Întrebări Game of Life 16 × 16", "răspunsuri din starea inițială"),
        ("rule-30.jsonl", "Rule 30, rânduri de 64 de celule", "salt peste k pași"),
        ("rule-30-center.jsonl", "Rule 30, coloana centrală", "predicția bitului următor"),
    ]
    for name, title, use in specs:
        path = data / name
        if not path.exists():
            continue
        meta = first_line(path)
        if meta["task"] == "questions":
            size = f"{meta['worlds']} lumi × 5 întrebări"
            examples = meta["worlds"] * 5
            unit = "perechi întrebare-răspuns"
        elif meta["task"] == "rule_30_center_column":
            size = f"{meta['steps'] + 1} generații dintr-o singură celulă"
            examples = meta["steps"] + 1
            unit = "biți"
        else:
            size = f"{meta['simulations']} simulări × {meta['steps']} pași"
            examples = meta["simulations"] * meta["steps"]
            unit = "tranziții"
        rows.append({
            "file": name,
            "title": title,
            "use": use,
            "size": size,
            "examples": examples,
            "unit": unit,
            "seed": meta.get("base_seed", meta.get("seed")),
            "split": meta.get("split_counts"),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
        })
    return rows


@torch.no_grad()
def game_of_life_demo(data, results, count):
    """Rust trajectories of the first test simulations and the NN rolling out on its own."""
    checkpoint = torch.load(results / "game-of-life" / "model.pt", map_location="cpu", weights_only=False)
    model = NextGenerationModel()
    model.load_state_dict(checkpoint["state_dict"] if "state_dict" in checkpoint else checkpoint["model_state"])
    model.eval()
    demos = []
    with (data / "game-of-life.jsonl").open(encoding="utf-8") as source:
        next(source)
        for line in source:
            record = json.loads(line)
            if record["split"] != "test":
                continue
            frames = np.asarray(record["generations"], dtype=np.uint8)
            current = torch.from_numpy(frames[0].astype(np.float32))[None, None]
            predicted = [frames[0]]
            for _ in range(len(frames) - 1):
                current = (model(current) >= 0).float()
                predicted.append(current[0, 0].numpy().astype(np.uint8))
            demos.append({
                "simulation_id": record["simulation_id"],
                "seed": record["seed"],
                "density": record["initial_density"],
                "rust": [text_grid(frame) for frame in frames],
                "nn": [text_grid(frame) for frame in predicted],
                "wrong_cells": [int((a != b).sum()) for a, b in zip(frames, predicted)],
            })
            if len(demos) == count:
                break
    return demos


def next_step_section(data, results):
    metrics = read_json(results / "game-of-life" / "metrics.json")
    names = {"cnn": "CNN (1.409 parametri)", "unchanged": "Grilă neschimbată", "all_dead": "Toate celulele moarte"}
    table = [
        {
            "method": names[key],
            "accuracy": item["overall"]["accuracy"],
            "f1": item["overall"]["f1_alive"],
            "exact": item["overall"]["exact_grid_accuracy"],
        }
        for key, item in metrics["test"].items()
    ]
    extended = read_json(results / "extended" / "summary.json")
    rollout = [
        {
            "size": size,
            "one_step": values["one_step"]["accuracy"]["mean"],
            "rollout_final": values["rollout_final"]["accuracy"]["mean"],
            "exact_final": values["rollout_final"]["exact_grid_accuracy"]["mean"],
        }
        for size, values in sorted(extended["summary"].items(), key=lambda item: int(item[0].split("x")[0]))
    ]
    diffusion = read_json(results / "diffusion" / "metrics.json")
    return {
        "table": table,
        "best_epoch": metrics["best_epoch"],
        "parameters": metrics["parameters"],
        "training_seconds": metrics["elapsed_seconds"],
        "rollout": rollout,
        "seeds": extended["seeds"],
        "demos": game_of_life_demo(data, results, 3),
        "diffusion": {
            "kernel": diffusion["kernel"],
            "parameters": diffusion["parameters"],
            "best_epoch": diffusion["best_epoch"],
            "one_step_mae": diffusion["one_step"]["all"]["nn"]["mae_c"],
            "rollout_final_mae": diffusion["rollout"]["final_step"]["nn"]["mae_c"],
            "unchanged_final_mae": diffusion["rollout"]["final_step"]["unchanged"]["mae_c"],
            "mean_final_mae": diffusion["rollout"]["final_step"]["global_mean"]["mae_c"],
        },
    }


def horizon_section(data, results):
    metrics = read_json(results / "horizon" / "metrics.json")
    examples = read_json(results / "horizon" / "examples.json")

    def compact(item):
        return {
            k: {
                "nn": row["nn"],
                "unchanged": row["unchanged"]["accuracy"],
                "majority": row["majority_cell"]["accuracy"],
                "parameters": row["parameters"],
                "best_epoch": row["best_epoch"],
            }
            for k, row in item.items()
        }

    def grids(item, one_row):
        return {
            k: {key: text_grid([value] if one_row else value) for key, value in example.items()}
            for k, example in item.items()
        }

    with (data / "rule-30-center.jsonl").open(encoding="utf-8") as source:
        next(source)
        bits = "".join(str(value) for value in json.loads(next(source))["values"][:1200])
    return {
        "game_of_life": compact(metrics["results"]["game_of_life"]),
        "rule_30": compact(metrics["results"]["rule_30"]),
        "examples": {
            "game_of_life": grids(examples["game_of_life"], False),
            "rule_30": grids(examples["rule_30"], True),
        },
        "center": {**metrics["center_column"], "first_bits": bits},
    }


def questions_section(results, per_regime):
    metrics = read_json(results / "questions" / "metrics.json")
    predictions = read_json(results / "questions" / "test-predictions.json")
    chosen = []
    # Deterministic choice: the first test worlds of each true regime, by world ID.
    for regime in ("extinct", "still", "oscillating", "unsettled"):
        same = sorted((p for p in predictions if p["truth"]["regime"] == regime), key=lambda p: p["world_id"])
        chosen += same[:per_regime]
    names = {
        "cnn": "CNN pe grilă",
        "statistics_mlp": "Statistici locale + MLP",
        "density_table": "Tabel pe densitate",
        "majority": "Clasa majoritară",
    }
    table = [
        {
            "method": names[key],
            "accuracy": item["regime"]["accuracy"],
            "macro_f1": item["regime"]["macro_f1"],
            "extinct_accuracy": item["regime"]["extinct_accuracy"],
            "settled_accuracy": item["regime"]["settled_accuracy"],
            "count_mae": item["count_alive"]["mae"],
            "settle_mae": item["settle_generation"]["mae"],
        }
        for key, item in metrics["metrics"].items()
    ]
    summary = metrics["summary"]
    cnn = metrics["metrics"]["cnn"]
    return {
        "horizon": summary["horizon"],
        "rows": summary["rows"],
        "columns": summary["columns"],
        "worlds": summary["worlds"],
        "regime_counts": summary["regime_counts"],
        "parameters": summary["parameters"]["cnn"],
        "best_epoch": summary["best_epoch"],
        "table": table,
        "confusion": cnn["regime"]["confusion"],
        "per_class": cnn["regime"]["per_class"],
        "by_density": cnn["by_density"],
        "history": metrics["history"],
        "examples": chosen,
    }


def build(args):
    data, results = Path(args.data), Path(args.results)
    summary = {
        "generated": date.today().isoformat(),
        "datasets": describe_datasets(data),
        "next_step": next_step_section(data, results),
    }
    if (results / "horizon" / "metrics.json").exists():
        summary["horizon"] = horizon_section(data, results)
    if (results / "questions" / "metrics.json").exists():
        summary["questions"] = questions_section(results, args.examples_per_regime)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Saved {output} ({output.stat().st_size // 1024} KiB)")
    return summary


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", default=ROOT / "data")
    parser.add_argument("--results", default=ROOT / "results")
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--examples-per-regime", type=int, default=6)
    return parser.parse_args(argv)


if __name__ == "__main__":
    build(parse_arguments())
