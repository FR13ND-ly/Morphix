"""L11 experiment: learn one Game of Life step from Morphix generations."""

import argparse
import csv
import hashlib
import json
import math
import platform
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from torch import nn
from torch.utils.data import DataLoader, TensorDataset


ROOT = Path(__file__).resolve().parent
SPLITS = ("train", "validation", "test")


class NextGenerationModel(nn.Module):
    def __init__(self):
        super().__init__()
        # A cell's next state depends only on its current 3 x 3 neighborhood.
        self.layers = nn.Sequential(
            nn.Conv2d(1, 32, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(32, 32, kernel_size=1),
            nn.ReLU(),
            nn.Conv2d(32, 1, kernel_size=1),
        )

    def forward(self, inputs):
        return self.layers(inputs)


def load_dataset(path, regression=False):
    """Keep every trajectory in exactly one split; derive adjacent frame pairs."""
    with Path(path).open(encoding="utf-8") as source:
        metadata = json.loads(next(source))
        if (
            metadata.get("kind") != "metadata"
            or metadata.get("format_version") != 1
            or metadata.get("task") != ("next_generation_regression" if regression else "next_generation")
        ):
            raise ValueError("Unsupported dataset format")
        automaton = metadata["automaton"]
        if regression:
            if (automaton["name"] != "Heat diffusion" or automaton["boundary"]["kind"] != "wrap"
                or metadata.get("property") != "temperature" or metadata.get("value_range") != [0, 100]):
                raise ValueError("Regression expects heat diffusion, temperature 0..100 and wrap boundaries")
        elif (
            automaton["name"] != "Game of Life"
            or automaton["boundary"]["kind"] != "fixed"
            or automaton["boundary"]["state"]["type_id"] != 0
        ):
            raise ValueError("This experiment expects Game of Life with dead boundaries")
        rows, columns, steps = (metadata[key] for key in ("rows", "columns", "steps"))
        if any(type(number) is not int or number < 1 for number in (rows, columns, steps)):
            raise ValueError("Invalid dimensions or step count")
        inputs = {split: [] for split in SPLITS}
        targets = {split: [] for split in SPLITS}
        origins = {split: [] for split in SPLITS}
        counts = dict.fromkeys(SPLITS, 0)
        seen_ids, seen_seeds = set(), set()
        for line_number, line in enumerate(source, start=2):
            record = json.loads(line)
            simulation_id, seed = record["simulation_id"], record["seed"]
            split = record["split"]
            if record.get("kind") != "simulation" or split not in SPLITS:
                raise ValueError(f"Line {line_number}: invalid simulation or split")
            if type(simulation_id) is not int or type(seed) is not int:
                raise ValueError(f"Line {line_number}: IDs and seeds must be integers")
            if simulation_id in seen_ids or seed in seen_seeds:
                raise ValueError(f"Line {line_number}: repeated simulation ID or seed")
            seen_ids.add(simulation_id)
            seen_seeds.add(seed)
            frames = np.asarray(record["generations"])
            if regression:
                if (frames.shape != (steps + 1, rows, columns) or frames.dtype.kind not in "iuf"
                    or not np.isfinite(frames).all() or (frames < 0).any() or (frames > 100).any()):
                    raise ValueError(f"Line {line_number}: invalid temperature grids")
            elif (frames.shape != (steps + 1, rows, columns) or frames.dtype.kind not in "iu"
                  or not np.isin(frames, [0, 1]).all()):
                raise ValueError(f"Line {line_number}: invalid binary generation grids")
            values = frames.astype(np.float32) / 100 if regression else frames.astype(np.float32)
            frames = torch.from_numpy(values).unsqueeze(1)
            inputs[split].append(frames[:-1])
            targets[split].append(frames[1:])
            counts[split] += 1
            origins[split].extend(
                {"simulation_id": simulation_id, "seed": seed, "generation": generation}
                for generation in range(steps)
            )
    if (
        len(seen_ids) != metadata["simulations"]
        or seen_ids != set(range(metadata["simulations"]))
        or counts != metadata["split_counts"]
        or len(seen_ids) * steps != metadata["pairs"]
        or any(count == 0 for count in counts.values())
    ):
        raise ValueError("Dataset is incomplete or its split counts do not match the metadata")
    datasets = {
        split: TensorDataset(torch.cat(inputs[split]), torch.cat(targets[split]))
        for split in SPLITS
    }
    return metadata, datasets, origins


def classification_metrics(prediction, target):
    prediction, target = prediction.bool(), target.bool()
    tp = int((prediction & target).sum())
    fp = int((prediction & ~target).sum())
    fn = int((~prediction & target).sum())
    tn = int((~prediction & ~target).sum())
    return {
        "grids": len(target),
        "cells": target.numel(),
        "accuracy": (tp + tn) / target.numel(),
        "precision_alive": tp / (tp + fp) if tp + fp else 0.0,
        "recall_alive": tp / (tp + fn) if tp + fn else 0.0,
        "f1_alive": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
        "exact_grid_accuracy": float((prediction == target).flatten(1).all(1).float().mean()),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
    }


def grouped_metrics(prediction, inputs, targets):
    changing = (inputs != targets).flatten(1).any(1)
    return {
        "overall": classification_metrics(prediction, targets),
        "changing": classification_metrics(prediction[changing], targets[changing])
        if changing.any()
        else None,
    }


def evaluate(model, loader, criterion):
    model.eval()
    loss_sum = 0.0
    predictions = []
    with torch.inference_mode():
        for inputs, targets in loader:
            logits = model(inputs)
            loss_sum += float(criterion(logits, targets)) * len(inputs)
            predictions.append(logits >= 0)
    return loss_sum / len(loader.dataset), torch.cat(predictions)


def dataset_summary(metadata, datasets):
    summary = {"metadata": metadata, "splits": {}}
    for split, dataset in datasets.items():
        inputs, targets = dataset.tensors
        changing = (inputs != targets).flatten(1).any(1)
        summary["splits"][split] = {
            "simulations": metadata["split_counts"][split],
            "pairs": len(dataset),
            "target_alive_fraction": float(targets.mean()),
            "changing_pairs": int(changing.sum()),
            "unchanged_pairs": int((~changing).sum()),
        }
    return summary


def save_figures(output, history, inputs, targets, predictions, origins):
    epochs = [row["epoch"] for row in history]
    figure, axes = plt.subplots(1, 2, figsize=(10, 4))
    axes[0].plot(epochs, [row["train_loss"] for row in history], label="Antrenare")
    axes[0].plot(epochs, [row["validation_loss"] for row in history], label="Validare")
    axes[0].set(title="Eroarea BCE", xlabel="Epoca", ylabel="Loss")
    axes[1].plot(epochs, [row["validation_f1"] for row in history], label="F1 celule vii")
    axes[1].plot(epochs, [row["validation_accuracy"] for row in history], label="Acuratete")
    axes[1].set(title="Performanta pe validare", xlabel="Epoca", ylim=(0, 1.02))
    for axis in axes:
        axis.legend()
        axis.grid(alpha=0.2)
    figure.tight_layout()
    figure.savefig(output / "training.png", dpi=160)
    plt.close(figure)

    # Show changing states from distinct test simulations, chosen without looking at errors.
    selected, selected_ids = [], set()
    for index, origin in enumerate(origins):
        if origin["simulation_id"] not in selected_ids and (inputs[index] != targets[index]).any():
            selected.append(index)
            selected_ids.add(origin["simulation_id"])
        if len(selected) == 4:
            break
    if not selected:
        selected = [0]
    figure, axes = plt.subplots(len(selected), 4, figsize=(11, 2.8 * len(selected)), squeeze=False)
    for row, index in enumerate(selected):
        grids = [inputs[index, 0], targets[index, 0], predictions[index, 0],
                 predictions[index, 0] != targets[index, 0]]
        for column, grid in enumerate(grids):
            axes[row, column].imshow(grid.numpy(), cmap="binary", vmin=0, vmax=1, interpolation="nearest")
            axes[row, column].set_xticks([])
            axes[row, column].set_yticks([])
        origin = origins[index]
        axes[row, 0].set_ylabel(f"Seed {origin['seed']}\nPas {origin['generation']}")
    for axis, title in zip(axes[0], ["Generatia curenta", "Rezultat Rust", "Predictie NN", "Erori"]):
        axis.set_title(title)
    figure.tight_layout()
    figure.savefig(output / "predictions.png", dpi=160)
    plt.close(figure)


def write_report(output, summary, metrics):
    settings = metrics["settings"]
    metadata = summary["metadata"]
    lines = [
        "# Morphix — experiment L11", "",
        "## Obiectiv", "",
        "Predicția unei singure generații Game of Life din grila curentă, cu o rețea neuronală.",
        "Etichetele sunt produse de simulatorul Rust. Exteriorul grilei conține celule moarte.", "",
        "## Dataset", "",
        f"- {metadata['simulations']} simulări independente, grile {metadata['rows']} × {metadata['columns']}.",
        f"- {metadata['steps']} tranziții pe simulare; {metadata['pairs']} perechi în total.",
        f"- Densități inițiale: {metadata['densities']}; seed inițial: {metadata['base_seed']}.",
        "- Separare 70% / 15% / 15% pe simulări întregi, cu seed-uri distincte.",
        "- Lumile stabile și tranzițiile repetate sunt păstrate; rezultatele pentru stările care se schimbă sunt raportate separat.", "",
        "| Set | Simulări | Perechi | Perechi cu schimbări | Proporție celule vii în ținte |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for split, data in summary["splits"].items():
        lines.append(f"| {split} | {data['simulations']} | {data['pairs']} | {data['changing_pairs']} | {data['target_alive_fraction']:.2%} |")
    lines += [
        "", "## Model și antrenare", "",
        "CNN: Conv 3×3 (1→32), ReLU, Conv 1×1 (32→32), ReLU, Conv 1×1 (32→1).",
        "Prima convoluție folosește padding cu zero. Modelul produce logits; loss: BCEWithLogitsLoss.",
        f"Optimizator Adam, learning rate {settings['learning_rate']}, batch {settings['batch_size']}, {settings['epochs']} epoci, seed {settings['seed']}.",
        f"{metrics['parameters']} parametri antrenabili. Prag de clasificare: 0.5 după sigmoid.",
        f"Checkpoint ales exclusiv după loss-ul de validare: epoca {metrics['best_epoch']}.",
        "Setul de test este evaluat după alegerea checkpoint-ului.", "",
        "## Rezultate pe test", "",
        "| Metodă | Subset | Acuratețe pe celule | F1 celule vii | Grile complet corecte |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for method, groups in metrics["test"].items():
        for subset, values in groups.items():
            if values is not None:
                lines.append(f"| {method} | {subset} | {values['accuracy']:.2%} | {values['f1_alive']:.4f} | {values['exact_grid_accuracy']:.2%} |")
    lines += [
        "", "`unchanged` prezice grila curentă; `all_dead` prezice numai celule moarte.",
        "`changing` include doar perechile în care generația corectă diferă de intrare.",
        "F1, precision și recall sunt 0 când numitorul lor este 0.", "",
        "![Antrenare](training.png)", "", "![Exemple de test](predictions.png)", "",
        "Exemplele reprezintă primele stări cu schimbări din patru simulări de test distincte; nu sunt alese după calitatea predicției.", "",
        "## Limite", "",
        "Experimentul învață un pas dintr-un singur automat. Nu interpretează descrieri și nu demonstrează stabilizare sau cicluri.",
        "Separarea pe seed-uri nu elimină configurațiile identice apărute natural în simulări diferite.",
        "Predicțiile repetate pe mai mulți pași nu au fost evaluate; o eroare se poate propaga.",
        "Reproducerea exactă este urmărită pe CPU cu aceleași versiuni; nu este garantată între platforme sau versiuni PyTorch.", "",
        f"SHA-256 dataset: `{metrics['dataset_sha256']}`.",
        f"Versiuni: Python {metrics['versions']['python']}, PyTorch {metrics['versions']['torch']}, NumPy {metrics['versions']['numpy']}, Matplotlib {metrics['versions']['matplotlib']}.",
        f"Durată antrenare și evaluare: {metrics['elapsed_seconds']:.1f} secunde.", "",
    ]
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")


def train(args):
    if args.epochs < 1 or args.batch_size < 1 or args.threads < 1:
        raise ValueError("Epochs, batch size and threads must be positive")
    if not math.isfinite(args.learning_rate) or args.learning_rate <= 0:
        raise ValueError("Learning rate must be finite and positive")
    if args.output.exists():
        raise ValueError("Output directory already exists; choose a new --output")
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    torch.use_deterministic_algorithms(True)
    metadata, datasets, origins = load_dataset(args.dataset)
    args.output.mkdir(parents=True)
    summary = dataset_summary(metadata, datasets)
    (args.output / "dataset-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    generator = torch.Generator().manual_seed(args.seed)
    train_loader = DataLoader(datasets["train"], batch_size=args.batch_size, shuffle=True, generator=generator)
    validation_loader = DataLoader(datasets["validation"], batch_size=args.batch_size)
    test_loader = DataLoader(datasets["test"], batch_size=args.batch_size)
    model = NextGenerationModel()
    criterion = nn.BCEWithLogitsLoss()
    optimizer = torch.optim.Adam(model.parameters(), lr=args.learning_rate)
    best_loss, best_epoch, best_state = float("inf"), 0, None
    history = []
    started = time.perf_counter()
    for epoch in range(1, args.epochs + 1):
        model.train()
        loss_sum = 0.0
        for inputs, targets in train_loader:
            optimizer.zero_grad()
            loss = criterion(model(inputs), targets)
            if not torch.isfinite(loss):
                raise ValueError("Training produced a non-finite loss")
            loss.backward()
            optimizer.step()
            loss_sum += float(loss.detach()) * len(inputs)
        validation_loss, validation_prediction = evaluate(model, validation_loader, criterion)
        if not math.isfinite(validation_loss):
            raise ValueError("Validation produced a non-finite loss")
        validation = classification_metrics(validation_prediction, datasets["validation"].tensors[1])
        history.append({"epoch": epoch, "train_loss": loss_sum / len(datasets["train"]),
                        "validation_loss": validation_loss, "validation_f1": validation["f1_alive"],
                        "validation_accuracy": validation["accuracy"]})
        if validation_loss < best_loss:
            best_loss, best_epoch = validation_loss, epoch
            best_state = {name: value.detach().clone() for name, value in model.state_dict().items()}
        print(f"Epoch {epoch:02d}/{args.epochs}: train={history[-1]['train_loss']:.5f} "
              f"validation={validation_loss:.5f} F1={validation['f1_alive']:.4f}", flush=True)
    model.load_state_dict(best_state)
    test_loss, predictions = evaluate(model, test_loader, criterion)
    inputs, targets = datasets["test"].tensors
    settings = {"epochs": args.epochs, "batch_size": args.batch_size,
                "learning_rate": args.learning_rate, "seed": args.seed, "threads": args.threads}
    with args.dataset.open("rb") as source:
        dataset_hash = hashlib.file_digest(source, "sha256").hexdigest()
    metrics = {
        "settings": settings,
        "best_epoch": best_epoch,
        "best_validation_loss": best_loss,
        "test_loss": test_loss,
        "parameters": sum(parameter.numel() for parameter in model.parameters()),
        "dataset_sha256": dataset_hash,
        "versions": {"python": platform.python_version(), "torch": torch.__version__,
                     "numpy": np.__version__, "matplotlib": matplotlib.__version__},
        "elapsed_seconds": time.perf_counter() - started,
        "test": {
            "cnn": grouped_metrics(predictions, inputs, targets),
            "unchanged": grouped_metrics(inputs, inputs, targets),
            "all_dead": grouped_metrics(torch.zeros_like(targets), inputs, targets),
        },
    }
    torch.save({"state_dict": best_state, "settings": settings,
                "best_epoch": best_epoch, "metadata": metadata,
                "dataset_sha256": dataset_hash}, args.output / "model.pt")
    (args.output / "metrics.json").write_text(json.dumps(metrics, indent=2, allow_nan=False), encoding="utf-8")
    with (args.output / "history.csv").open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=history[0].keys())
        writer.writeheader()
        writer.writerows(history)
    save_figures(args.output, history, inputs, targets, predictions, origins["test"])
    write_report(args.output, summary, metrics)
    result = metrics["test"]["cnn"]["overall"]
    print(f"Test: accuracy={result['accuracy']:.4%}, F1={result['f1_alive']:.4f}, "
          f"exact grids={result['exact_grid_accuracy']:.4%}", flush=True)
    print(f"Report: {args.output / 'report.md'}", flush=True)
    return metrics


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/game-of-life.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "results/game-of-life")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--learning-rate", type=float, default=0.003)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=4)
    return parser.parse_args()


if __name__ == "__main__":
    try:
        train(parse_arguments())
    except (ValueError, KeyError, OSError, StopIteration, RuntimeError) as error:
        raise SystemExit(f"Experiment failed: {error}") from error
