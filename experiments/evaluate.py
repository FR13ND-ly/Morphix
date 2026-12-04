"""Evaluate a saved Game of Life model on single steps and autonomous rollouts."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

import torch
from torch import nn
from torch.utils.data import DataLoader

from train import ROOT, NextGenerationModel, classification_metrics, load_dataset
from train import evaluate as evaluate_one_step
from matplotlib import pyplot as plt


def test_trajectories(metadata, datasets, origins, steps):
    if not 1 <= steps <= metadata["steps"]:
        raise ValueError(f"Steps must be between 1 and {metadata['steps']}")
    groups = {}
    for index, origin in enumerate(origins["test"]):
        groups.setdefault(origin["simulation_id"], []).append(index)
    inputs, targets = datasets["test"].tensors
    initial, expected, identities = [], [], []
    for indices in groups.values():
        indices.sort(key=lambda index: origins["test"][index]["generation"])
        initial.append(inputs[indices[0]])
        expected.append(targets[indices[:steps]])
        identities.append(origins["test"][indices[0]])
    return torch.stack(initial), torch.stack(expected, dim=1), identities


def rollout(model, initial, steps):
    if steps < 1:
        raise ValueError("Steps must be positive")
    model.eval()
    current = initial.clone()
    predictions = []
    with torch.inference_mode():
        for _ in range(steps):
            # Only the previous prediction is fed back; no reference frames enter here.
            current = (model(current) >= 0).float()
            predictions.append(current)
    return torch.stack(predictions)


def rollout_metrics(predictions, expected, identities):
    per_step = []
    wrong = (predictions != expected).flatten(2).any(2)
    for step in range(len(expected)):
        per_step.append({"step": step + 1, **classification_metrics(predictions[step], expected[step])})
    per_simulation = []
    for index, identity in enumerate(identities):
        errors = wrong[:, index].nonzero().flatten()
        per_simulation.append({
            "simulation_id": identity["simulation_id"],
            "seed": identity["seed"],
            "first_error_step": int(errors[0]) + 1 if len(errors) else None,
            "correct_steps": int((~wrong[:, index]).sum()),
        })
    return {
        "overall": classification_metrics(predictions.flatten(0, 1), expected.flatten(0, 1)),
        "final_step": per_step[-1],
        "per_step": per_step,
        "per_simulation": per_simulation,
        "error_free_simulations": int((~wrong.any(0)).sum()),
    }


def save_figures(output, initial, predictions, expected, metrics, identity):
    steps = [row["step"] for row in metrics["per_step"]]
    figure, axes = plt.subplots(1, 2, figsize=(10, 4))
    axes[0].plot(steps, [row["accuracy"] for row in metrics["per_step"]], label="Acuratete celule")
    axes[0].plot(steps, [row["f1_alive"] for row in metrics["per_step"]], "--", label="F1 celule vii")
    axes[1].plot(steps, [row["exact_grid_accuracy"] for row in metrics["per_step"]], label="Grile complet corecte")
    for axis in axes:
        axis.set(xlabel="Pas prezis", ylim=(0, 1.02))
        axis.grid(alpha=0.2)
        axis.legend()
    figure.tight_layout()
    figure.savefig(output / "rollout.png", dpi=160)
    plt.close(figure)

    snapshots = sorted({0, 1, len(predictions)} | {step for step in (5, 10, 25) if step <= len(predictions)})
    figure, axes = plt.subplots(3, len(snapshots), figsize=(2.3 * len(snapshots), 7), squeeze=False)
    for column, step in enumerate(snapshots):
        reference = initial[0, 0] if step == 0 else expected[step - 1, 0, 0]
        predicted = initial[0, 0] if step == 0 else predictions[step - 1, 0, 0]
        for row, grid in enumerate((reference, predicted, reference != predicted)):
            axes[row, column].imshow(grid.numpy(), cmap="binary", vmin=0, vmax=1, interpolation="nearest")
            axes[row, column].set(xticks=[], yticks=[])
        axes[0, column].set_title(f"Pas {step}")
    for row, label in enumerate(("Rust", "NN", "Erori")):
        axes[row, 0].set_ylabel(label)
    figure.suptitle(f"Prima simulare de test: ID {identity['simulation_id']}, seed {identity['seed']}")
    figure.tight_layout()
    figure.savefig(output / "rollout-example.png", dpi=160)
    plt.close(figure)


def evaluate_checkpoint(args):
    if args.threads < 1:
        raise ValueError("Threads must be positive")
    if args.output.exists():
        raise ValueError("Output directory already exists; choose a new --output")
    torch.set_num_threads(args.threads)
    torch.use_deterministic_algorithms(True)
    metadata, datasets, origins = load_dataset(args.dataset)
    checkpoint = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    training = checkpoint["metadata"]
    if training["automaton"] != metadata["automaton"]:
        raise ValueError("Evaluation must use the same automaton and boundary as training")
    if metadata != training:
        training_seeds = set(range(training["base_seed"], training["base_seed"] + training["simulations"]))
        evaluation_seeds = {origin["seed"] for split in origins.values() for origin in split}
        if training_seeds & evaluation_seeds:
            raise ValueError("New evaluation datasets must use seeds outside the original dataset")
    initial, expected, identities = test_trajectories(metadata, datasets, origins, args.steps)
    model = NextGenerationModel()
    model.load_state_dict(checkpoint["state_dict"])
    loader = DataLoader(datasets["test"], batch_size=64)
    one_step_loss, one_step_prediction = evaluate_one_step(model, loader, nn.BCEWithLogitsLoss())
    predictions = rollout(model, initial, args.steps)
    metrics = rollout_metrics(predictions, expected, identities)
    with args.dataset.open("rb") as source:
        dataset_hash = hashlib.file_digest(source, "sha256").hexdigest()
    result = {
        "checkpoint": str(args.checkpoint.resolve()),
        "training_seed": checkpoint["settings"]["seed"],
        "checkpoint_epoch": checkpoint["best_epoch"],
        "dataset": str(args.dataset.resolve()),
        "dataset_sha256": dataset_hash,
        "rows": metadata["rows"], "columns": metadata["columns"],
        "steps": args.steps, "test_simulations": len(identities),
        "new_dimensions": (metadata["rows"], metadata["columns"]) != (training["rows"], training["columns"]),
        "one_step": {"loss": one_step_loss, **classification_metrics(one_step_prediction, datasets["test"].tensors[1])},
        "rollout": metrics,
    }
    args.output.mkdir(parents=True)
    (args.output / "metrics.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    with (args.output / "steps.csv").open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=metrics["per_step"][0].keys())
        writer.writeheader()
        writer.writerows(metrics["per_step"])
    save_figures(args.output, initial, predictions, expected, metrics, identities[0])
    print(f"Seed {result['training_seed']}, grid {metadata['rows']}x{metadata['columns']}: "
          f"{metrics['error_free_simulations']}/{len(identities)} error-free rollouts of {args.steps} steps", flush=True)
    return result


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=ROOT / "results/game-of-life/model.pt")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/game-of-life.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "results/rollout")
    parser.add_argument("--steps", type=int, default=50)
    parser.add_argument("--threads", type=int, default=4)
    return parser.parse_args()


if __name__ == "__main__":
    try:
        evaluate_checkpoint(parse_arguments())
    except (ValueError, KeyError, OSError, StopIteration, RuntimeError) as error:
        raise SystemExit(f"Evaluation failed: {error}") from error
