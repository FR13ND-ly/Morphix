"""L11 regression experiment: learn heat diffusion from Rust generations."""

import argparse
import csv
import hashlib
import json
import math
import platform
from pathlib import Path

import torch
from torch import nn
from torch.utils.data import DataLoader

from train import ROOT, load_dataset
from evaluate import test_trajectories
from matplotlib import pyplot as plt


class DiffusionModel(nn.Module):
    def __init__(self):
        super().__init__()
        # Nine coefficients are learned; circular padding matches Rust's wrap boundary.
        self.convolution = nn.Conv2d(1, 1, kernel_size=3, padding=1,
                                     padding_mode="circular", bias=False)

    def forward(self, inputs):
        return self.convolution(inputs)


def regression_metrics(prediction, target):
    error_c = (prediction.double() - target.double()) * 100
    return {
        "mae_c": float(error_c.abs().mean()),
        "rmse_c": float(error_c.square().mean().sqrt()),
        "mse_c2": float(error_c.square().mean()),
        "max_error_c": float(error_c.abs().max()),
        "minimum_c": float(prediction.min()) * 100,
        "maximum_c": float(prediction.max()) * 100,
        "out_of_range_cells": int(((prediction < 0) | (prediction > 1)).sum()),
    }


def predict_batches(model, loader):
    model.eval()
    predictions = []
    with torch.inference_mode():
        for inputs, _ in loader:
            predictions.append(model(inputs))
    return torch.cat(predictions)


def float_rollout(model, initial, steps):
    if steps < 1:
        raise ValueError("Steps must be positive")
    model.eval()
    current = initial.clone()
    states = []
    with torch.inference_mode():
        for _ in range(steps):
            current = model(current)
            if not torch.isfinite(current).all():
                raise ValueError("Autonomous prediction became non-finite")
            states.append(current)
    return torch.stack(states)


def save_figures(output, history, initial, predicted, expected, steps, identity):
    figure, axes = plt.subplots(1, 2, figsize=(11, 4))
    axes[0].plot([row["epoch"] for row in history], [row["train_loss"] for row in history], label="Antrenare")
    axes[0].plot([row["epoch"] for row in history], [row["validation_loss"] for row in history], label="Validare")
    axes[0].set(xlabel="Epoca", ylabel="MSE normalizat", yscale="log", title="Antrenare")
    axes[1].plot([row["step"] for row in steps], [row["mae_c"] for row in steps], label="MAE")
    axes[1].plot([row["step"] for row in steps], [row["rmse_c"] for row in steps], label="RMSE")
    axes[1].set(xlabel="Pas autonom", ylabel="Eroare (°C)", title="Predictii consecutive")
    for axis in axes:
        axis.legend()
        axis.grid(alpha=0.2)
    figure.tight_layout()
    figure.savefig(output / "training-and-rollout.png", dpi=160)
    plt.close(figure)

    snapshots = sorted({0, 1, len(predicted)} | {step for step in (5, 10, 25) if step <= len(predicted)})
    figure, axes = plt.subplots(3, len(snapshots), figsize=(2.3 * len(snapshots), 7),
                                squeeze=False, layout="constrained")
    maximum_error = max(float((predicted[:, 0] - expected[:, 0]).abs().max()) * 100, 1e-8)
    for column, step in enumerate(snapshots):
        target = initial[0, 0] if step == 0 else expected[step - 1, 0, 0]
        prediction = initial[0, 0] if step == 0 else predicted[step - 1, 0, 0]
        for row, grid in enumerate((target, prediction)):
            heat = axes[row, column].imshow(grid.numpy() * 100, vmin=0, vmax=100, cmap="inferno")
        error = axes[2, column].imshow((target - prediction).abs().numpy() * 100,
                                      vmin=0, vmax=maximum_error, cmap="magma")
        for row in range(3):
            axes[row, column].set(xticks=[], yticks=[])
        axes[0, column].set_title(f"Pas {step}")
    for row, label in enumerate(("Rust", "NN", "Eroare absoluta")):
        axes[row, 0].set_ylabel(label)
    figure.colorbar(heat, ax=axes[:2].flatten().tolist(), label="Temperatura (°C)", shrink=0.7)
    figure.colorbar(error, ax=axes[2].tolist(), label="Eroare (°C)", shrink=0.8)
    figure.suptitle(f"Difuzie: prima simulare de test, seed {identity['seed']}")
    figure.savefig(output / "heatmaps.png", dpi=160)
    plt.close(figure)


def write_report(output, metadata, history, metrics):
    lines = [
        "# Morphix — difuzie: experiment de regresie", "", "## Date și model", "",
        f"{metadata['simulations']} simulări pe grile {metadata['rows']} × {metadata['columns']}, câte {metadata['steps']} tranziții: {metadata['pairs']} perechi.",
        f"Separare pe simulări și seed-uri: {metadata['split_counts']}.",
        "Datele provin din simulatorul Rust: temperaturi 0–100 °C, frontiere circulare, inițializări uniforme aleatorii sau puncte calde pe fundal rece.",
        "Actualizarea corectă este media dintre temperatura celulei și cele patru temperaturi vecine.",
        "Modelul are un singur strat convoluțional 3×3, fără bias, cu 9 coeficienți învățați din date. Regula este liniară, de aceea folosim un model liniar.",
        "Coeficienții sunt inițializați aleatoriu; nu îi fixăm la media corectă. Padding-ul circular respectă frontiera automatului.",
        "Temperaturile sunt împărțite la 100 înainte de antrenare. Loss-ul este MSE pe valorile normalizate; metricile de mai jos sunt în °C.",
        f"Adam, learning rate inițial 0.01, redus de zece ori la fiecare 10 epoci, batch 64, {len(history)} epoci, seed {metrics['seed']}.",
        f"Checkpoint-ul este ales după MSE de validare: epoca {metrics['best_epoch']}. Testul este evaluat ulterior.", "",
        "## Predicția unei singure generații", "",
        "| Subset | Metodă | MAE (°C) | RMSE (°C) | Eroare maximă (°C) |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for subset, methods in metrics["one_step"].items():
        for method, values in methods.items():
            lines.append(f"| {subset} | {method} | {values['mae_c']:.6g} | {values['rmse_c']:.6g} | {values['max_error_c']:.6g} |")
    lines += [
        "", "`first_step` include doar tranziția 0→1, pentru a evalua stări înainte de netezire.",
        "`unchanged` păstrează grila de intrare; `global_mean` prezice temperatura medie a acestei grile în toate celulele.", "",
        "## Evoluție autonomă", "",
        f"Modelul primește numai lumea inițială și își folosește propriile valori continue timp de {metrics['steps']} pași, fără rotunjire sau limitare artificială.", "",
        "| Subset | Metodă | MAE (°C) | RMSE (°C) | Eroare maximă (°C) |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for subset in ("overall", "final_step"):
        for method, values in metrics["rollout"][subset].items():
            lines.append(f"| {subset} | {method} | {values['mae_c']:.6g} | {values['rmse_c']:.6g} | {values['max_error_c']:.6g} |")
    lines += [
        "", f"Deriva medie absolută a temperaturii medii la ultimul pas: {metrics['per_step'][-1]['mean_temperature_drift_c']:.6g} °C.",
        f"Celule prezise în afara intervalului 0–100 °C, cumulat: {metrics['rollout']['overall']['nn']['out_of_range_cells']}.",
        "Limitele minime/maxime și erorile fiecărui pas sunt salvate în `metrics.json` și `steps.csv`.", "",
        "## Coeficienți învățați", "", "```text",
    ]
    lines += [" ".join(f"{value: .7f}" for value in row) for row in metrics["kernel"]]
    lines += ["```", "", f"Suma coeficienților: {sum(sum(row) for row in metrics['kernel']):.9f}.", "",
              "![Antrenare și evoluție](training-and-rollout.png)", "",
              "![Temperaturi și erori](heatmaps.png)", "", "## Limite și reproducere", "",
              "Acesta este un experiment separat pentru o regulă liniară de difuzie. Nu este un model universal pentru orice ecuație sau automat.",
              "Datele de la generații târzii sunt mai netede; de aceea raportăm separat primul pas și comparăm cu două metode simple.",
              "Modelul nu impune conservarea temperaturii medii sau intervalul fizic; aceste proprietăți sunt măsurate în evaluare.",
              f"SHA-256 dataset: `{metrics['dataset_sha256']}`.",
              f"Versiuni: Python {platform.python_version()}, PyTorch {torch.__version__}.", ""]
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")


def train_diffusion(args):
    if args.epochs < 1 or args.threads < 1:
        raise ValueError("Epochs and threads must be positive")
    if args.output.exists():
        raise ValueError("Output directory already exists; choose a new --output")
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    torch.use_deterministic_algorithms(True)
    metadata, datasets, origins = load_dataset(args.dataset, regression=True)
    initial, expected, identities = test_trajectories(metadata, datasets, origins, args.steps)
    args.output.mkdir(parents=True)
    generator = torch.Generator().manual_seed(args.seed)
    train_loader = DataLoader(datasets["train"], batch_size=64, shuffle=True, generator=generator)
    validation_loader = DataLoader(datasets["validation"], batch_size=64)
    test_loader = DataLoader(datasets["test"], batch_size=64)
    model = DiffusionModel()
    criterion = nn.MSELoss()
    optimizer = torch.optim.Adam(model.parameters(), lr=0.01)
    scheduler = torch.optim.lr_scheduler.StepLR(optimizer, step_size=10, gamma=0.1)
    best_loss, best_epoch, best_state = float("inf"), 0, None
    history = []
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
        prediction = predict_batches(model, validation_loader)
        validation_loss = float(criterion(prediction, datasets["validation"].tensors[1]))
        if not math.isfinite(validation_loss):
            raise ValueError("Validation produced a non-finite loss")
        history.append({"epoch": epoch, "train_loss": loss_sum / len(datasets["train"]),
                        "validation_loss": validation_loss, "learning_rate": optimizer.param_groups[0]["lr"]})
        if validation_loss < best_loss:
            best_loss, best_epoch = validation_loss, epoch
            best_state = {name: value.detach().clone() for name, value in model.state_dict().items()}
        scheduler.step()
        print(f"Epoch {epoch:02d}/{args.epochs}: train MSE={history[-1]['train_loss']:.8g}, "
              f"validation MSE={validation_loss:.8g}", flush=True)
    model.load_state_dict(best_state)
    prediction = predict_batches(model, test_loader)
    inputs, targets = datasets["test"].tensors
    first = torch.tensor([origin["generation"] == 0 for origin in origins["test"]])
    baselines = {"nn": prediction, "unchanged": inputs,
                 "global_mean": inputs.mean(dim=(-1, -2), keepdim=True).expand_as(inputs)}
    predicted = float_rollout(model, initial, args.steps)
    fixed = initial.unsqueeze(0).expand_as(expected)
    mean = initial.mean(dim=(-1, -2), keepdim=True).unsqueeze(0).expand_as(expected)
    per_step = []
    for step in range(args.steps):
        drift = (predicted[step].double().mean(dim=(-1, -2)) - initial.double().mean(dim=(-1, -2))).abs().mean() * 100
        per_step.append({"step": step + 1, **regression_metrics(predicted[step], expected[step]),
                         "mean_temperature_drift_c": float(drift)})
    with args.dataset.open("rb") as source:
        dataset_hash = hashlib.file_digest(source, "sha256").hexdigest()
    metrics = {
        "seed": args.seed, "best_epoch": best_epoch, "best_validation_loss": best_loss,
        "steps": args.steps, "parameters": sum(parameter.numel() for parameter in model.parameters()),
        "dataset_sha256": dataset_hash, "kernel": model.convolution.weight.detach()[0, 0].tolist(),
        "one_step": {"all": {name: regression_metrics(value, targets) for name, value in baselines.items()},
                     "first_step": {name: regression_metrics(value[first], targets[first]) for name, value in baselines.items()}},
        "rollout": {
            "overall": {name: regression_metrics(value, expected) for name, value in {"nn": predicted, "unchanged": fixed, "global_mean": mean}.items()},
            "final_step": {name: regression_metrics(value[-1], expected[-1]) for name, value in {"nn": predicted, "unchanged": fixed, "global_mean": mean}.items()},
        },
        "per_step": per_step,
    }
    torch.save({"task": "diffusion_regression", "state_dict": best_state, "metadata": metadata,
                "dataset_sha256": dataset_hash, "seed": args.seed, "best_epoch": best_epoch}, args.output / "model.pt")
    (args.output / "metrics.json").write_text(json.dumps(metrics, indent=2, allow_nan=False), encoding="utf-8")
    for filename, rows in (("history.csv", history), ("steps.csv", per_step)):
        with (args.output / filename).open("w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    save_figures(args.output, history, initial, predicted, expected, per_step, identities[0])
    write_report(args.output, metadata, history, metrics)
    print(f"Test one-step MAE: {metrics['one_step']['all']['nn']['mae_c']:.6g} °C; "
          f"step {args.steps} MAE: {metrics['rollout']['final_step']['nn']['mae_c']:.6g} °C", flush=True)
    print(f"Report: {args.output / 'report.md'}", flush=True)
    return metrics


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/diffusion.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT / "results/diffusion")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--steps", type=int, default=50)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=4)
    return parser.parse_args()


if __name__ == "__main__":
    try:
        train_diffusion(parse_arguments())
    except (ValueError, KeyError, OSError, StopIteration, RuntimeError) as error:
        raise SystemExit(f"Diffusion experiment failed: {error}") from error
