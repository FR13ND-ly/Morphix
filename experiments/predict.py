"""Show a saved model's prediction for one transition from the test set."""

import argparse
import json
from pathlib import Path

import torch

from train import ROOT, NextGenerationModel, classification_metrics, load_dataset
from matplotlib import pyplot as plt


def predict(args):
    if args.generation < 0:
        raise ValueError("Generation must be non-negative")
    torch.set_num_threads(4)
    metadata, datasets, origins = load_dataset(args.dataset)
    checkpoint = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    if checkpoint["metadata"] != metadata:
        raise ValueError("Dataset metadata differs from checkpoint; use the original experiment dataset")
    index = next(
        (
            index
            for index, origin in enumerate(origins["test"])
            if origin["generation"] == args.generation
            and (args.simulation_id is None or origin["simulation_id"] == args.simulation_id)
        ),
        None,
    )
    if index is None:
        raise ValueError("No such transition in the test set; choose a test simulation and a valid generation")

    model = NextGenerationModel()
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    inputs, targets = datasets["test"].tensors
    current = inputs[index:index + 1]
    expected = targets[index:index + 1]
    with torch.inference_mode():
        logits = model(current)
        probabilities = torch.sigmoid(logits)
        prediction = logits >= 0
    errors = prediction != expected
    metrics = classification_metrics(prediction, expected)
    origin = origins["test"][index]
    result = {
        "simulation_id": origin["simulation_id"],
        "seed": origin["seed"],
        "split": "test",
        "generation": args.generation,
        "predicted_generation": args.generation + 1,
        "checkpoint_epoch": checkpoint["best_epoch"],
        "checkpoint": str(args.checkpoint.resolve()),
        "dataset": str(args.dataset.resolve()),
        "input": current[0, 0].int().tolist(),
        "expected": expected[0, 0].int().tolist(),
        "prediction": prediction[0, 0].int().tolist(),
        "probabilities": probabilities[0, 0].tolist(),
        "wrong_cells": int(errors.sum()),
        "metrics": metrics,
    }
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "prediction.json").write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )

    figure, axes = plt.subplots(1, 4, figsize=(11, 3.4))
    grids = [current[0, 0], expected[0, 0], prediction[0, 0], errors[0, 0]]
    titles = ["Generatia curenta", "Rezultat Rust", "Predictie NN", "Erori"]
    for axis, grid, title in zip(axes, grids, titles):
        axis.imshow(grid.numpy(), cmap="binary", vmin=0, vmax=1, interpolation="nearest")
        axis.set(title=title, xticks=[], yticks=[])
    figure.suptitle(
        f"Test: simularea {origin['simulation_id']}, seed {origin['seed']}, "
        f"pas {args.generation} → {args.generation + 1} | "
        f"{result['wrong_cells']} / {metrics['cells']} celule gresite"
    )
    figure.tight_layout()
    figure.savefig(args.output / "prediction.png", dpi=160)
    plt.close(figure)
    print(
        f"Test simulation {origin['simulation_id']} (seed {origin['seed']}): "
        f"generation {args.generation} -> {args.generation + 1}"
    )
    print(f"Wrong cells: {result['wrong_cells']} / {metrics['cells']}; F1 alive: {metrics['f1_alive']:.4f}")
    print(f"Image: {args.output / 'prediction.png'}")
    return result


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=ROOT / "results/game-of-life/model.pt")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/game-of-life.jsonl")
    parser.add_argument("--simulation-id", type=int, help="A simulation ID from the test split")
    parser.add_argument("--generation", type=int, default=0)
    parser.add_argument("--output", type=Path, default=ROOT / "results/demo")
    return parser.parse_args()


if __name__ == "__main__":
    try:
        predict(parse_arguments())
    except (ValueError, KeyError, OSError, StopIteration, RuntimeError) as error:
        raise SystemExit(f"Prediction failed: {error}") from error
