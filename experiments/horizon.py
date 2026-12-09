"""L11 extension: how far ahead can a network jump without simulating the steps in between?

1. Game of Life (20 x 20, dead border): predict generation t + k directly from generation t.
2. Rule 30 (one row of 64 cells, dead border): the same question for k = 1 ... 16.
3. Rule 30 center column grown from one live cell: predict the next bit from the previous ones,
   the setting of the Rule 30 Prize problems.

Every label is produced by the Morphix simulator (``export_dataset``). Each model has exactly
the receptive field the rule needs (k layers of 3-wide convolutions), so a failure comes from
learning, not from missing information.
"""

import argparse
import hashlib
import json
import platform
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from torch import nn

from train import classification_metrics

ROOT = Path(__file__).resolve().parent
SPLITS = ("train", "validation", "test")


def load_frames(path, automaton, task="next_generation"):
    """Return {split: uint8 array [simulations, steps + 1, rows, columns]} and the metadata."""
    with Path(path).open(encoding="utf-8") as source:
        metadata = json.loads(next(source))
        if (
            metadata.get("kind") != "metadata"
            or metadata.get("format_version") != 1
            or metadata.get("task") != task
            or metadata["automaton"]["name"] != automaton
            or metadata["automaton"]["boundary"]["kind"] != "fixed"
        ):
            raise ValueError(f"Expected a {automaton} dataset with a fixed border")
        shape = (metadata["steps"] + 1, metadata["rows"], metadata["columns"])
        frames = {split: [] for split in SPLITS}
        seen = set()
        for line_number, line in enumerate(source, start=2):
            record = json.loads(line)
            if record.get("kind") != "simulation" or record.get("split") not in SPLITS:
                raise ValueError(f"Line {line_number}: invalid simulation record")
            if record["simulation_id"] in seen:
                raise ValueError(f"Line {line_number}: repeated simulation ID")
            seen.add(record["simulation_id"])
            values = np.asarray(record["generations"], dtype=np.uint8)
            if values.shape != shape or not np.isin(values, [0, 1]).all():
                raise ValueError(f"Line {line_number}: invalid generations")
            frames[record["split"]].append(values)
    if seen != set(range(metadata["simulations"])) or {
        split: len(items) for split, items in frames.items()
    } != metadata["split_counts"]:
        raise ValueError("Dataset is incomplete or its split counts do not match the metadata")
    return metadata, {split: np.stack(items) for split, items in frames.items()}


def load_center_column(path):
    with Path(path).open(encoding="utf-8") as source:
        metadata = json.loads(next(source))
        record = json.loads(next(source))
    if metadata.get("task") != "rule_30_center_column" or record.get("kind") != "center_column":
        raise ValueError("Expected a Rule 30 center column")
    values = np.asarray(record["values"], dtype=np.uint8)
    if values.shape != (metadata["steps"] + 1,) or not np.isin(values, [0, 1]).all():
        raise ValueError("Invalid center column")
    return metadata, values


def jump_pairs(frames, k):
    """All (t, t + k) pairs inside each trajectory; no pair crosses two simulations."""
    inputs = frames[:, :-k].reshape(-1, *frames.shape[2:])
    targets = frames[:, k:].reshape(-1, *frames.shape[2:])
    return torch.from_numpy(inputs.astype(np.float32)), torch.from_numpy(targets.astype(np.float32))


class JumpNet(nn.Module):
    """k blocks of (3-wide convolution, 1-wide convolution): receptive field 2k + 1."""

    def __init__(self, k, width, dimensions):
        super().__init__()
        convolution = nn.Conv2d if dimensions == 2 else nn.Conv1d
        layers, channels = [], 1
        for _ in range(k):
            layers += [
                convolution(channels, width, 3, padding=1),  # zero padding = dead border
                nn.ReLU(),
                convolution(width, width, 1),
                nn.ReLU(),
            ]
            channels = width
        layers.append(convolution(width, 1, 1))
        self.layers = nn.Sequential(*layers)

    def forward(self, grids):
        return self.layers(grids.unsqueeze(1)).squeeze(1)


def dihedral(batch, index):
    """One of the 8 symmetries of a square grid; Game of Life commutes with all of them."""
    if index >= 4:
        batch = torch.flip(batch, dims=(-1,))
    return torch.rot90(batch, index % 4, dims=(-2, -1))


def train_jump(k, data, args, dimensions, augment):
    torch.manual_seed(args.seed)
    generator = torch.Generator().manual_seed(args.seed)
    train_x, train_y = jump_pairs(data["train"], k)
    validation_x, validation_y = jump_pairs(data["validation"], k)
    model = JumpNet(k, args.width, dimensions)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.learning_rate)
    criterion = nn.BCEWithLogitsLoss()
    best, best_state, history = None, None, []
    for epoch in range(1, args.epochs + 1):
        model.train()
        order = torch.randperm(len(train_x), generator=generator)
        for start in range(0, len(order), args.batch_size):
            index = order[start : start + args.batch_size]
            x, y = train_x[index], train_y[index]
            if augment:
                symmetry = int(torch.randint(8, (1,), generator=generator))
                x, y = dihedral(x, symmetry), dihedral(y, symmetry)
            loss = criterion(model(x), y)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        model.eval()
        with torch.no_grad():
            logits = torch.cat([model(validation_x[s : s + 1024]) for s in range(0, len(validation_x), 1024)])
            validation_loss = float(criterion(logits, validation_y))
            accuracy = float(((logits >= 0).float() == validation_y).float().mean())
        history.append({"epoch": epoch, "validation_loss": validation_loss, "validation_accuracy": accuracy})
        if best is None or validation_loss < best["validation_loss"]:
            best = history[-1]
            best_state = {key: value.clone() for key, value in model.state_dict().items()}
    model.load_state_dict(best_state)
    print(f"  k={k}: best epoch {best['epoch']}, validation accuracy {best['validation_accuracy']:.4f}")
    return model, best["epoch"], history


@torch.no_grad()
def jump_metrics(model, frames, k):
    inputs, targets = jump_pairs(frames, k)
    model.eval()
    predictions = torch.cat([
        (model(inputs[start : start + 1024]) >= 0).float()
        for start in range(0, len(inputs), 1024)
    ])
    changing = inputs != targets

    def summary(prediction):
        result = classification_metrics(prediction, targets)
        result["changing_cell_accuracy"] = (
            float((prediction[changing] == targets[changing]).float().mean()) if changing.any() else 1.0
        )
        return {key: result[key] for key in (
            "accuracy", "f1_alive", "exact_grid_accuracy", "changing_cell_accuracy", "grids")}

    majority = float(targets.mean() >= 0.5)
    return {
        "nn": summary(predictions),
        "unchanged": summary(inputs),
        "majority_cell": summary(torch.full_like(targets, majority)),
    }, predictions


def run_jumps(name, data, ks, args, dimensions, augment):
    results, examples = {}, {}
    for k in ks:
        started = time.perf_counter()
        model, best_epoch, history = train_jump(k, data, args, dimensions, augment)
        metrics, predictions = jump_metrics(model, data["test"], k)
        metrics.update(
            best_epoch=best_epoch,
            parameters=sum(p.numel() for p in model.parameters()),
            seconds=time.perf_counter() - started,
            history=history,
        )
        results[str(k)] = metrics
        # First test simulation, first generation: same pair for every k, chosen before training.
        inputs, targets = jump_pairs(data["test"][:1], k)
        examples[str(k)] = {
            "input": inputs[0].int().tolist(),
            "truth": targets[0].int().tolist(),
            "prediction": predictions[0].int().tolist(),
        }
        print(f"{name} k={k}: NN accuracy {metrics['nn']['accuracy']:.4f}, "
              f"exact grids {metrics['nn']['exact_grid_accuracy']:.3f}, "
              f"unchanged {metrics['unchanged']['accuracy']:.4f}")
    return results, examples


def center_column(values, args, window):
    """Predict bit t from bits t - window ... t - 1; contiguous train/validation/test blocks."""
    torch.manual_seed(args.seed)
    inputs = np.lib.stride_tricks.sliding_window_view(values[:-1], window).astype(np.float32)
    targets = values[window:].astype(np.float32)
    size = len(targets)
    bounds = {"train": (0, size * 70 // 100), "validation": (size * 70 // 100, size * 85 // 100),
              "test": (size * 85 // 100, size)}
    tensors = {
        split: (torch.from_numpy(inputs[a:b]), torch.from_numpy(targets[a:b]))
        for split, (a, b) in bounds.items()
    }
    model = nn.Sequential(nn.Linear(window, 128), nn.ReLU(), nn.Linear(128, 128), nn.ReLU(), nn.Linear(128, 1))
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
    criterion = nn.BCEWithLogitsLoss()
    generator = torch.Generator().manual_seed(args.seed)
    best, best_state = None, None
    train_x, train_y = tensors["train"]
    for epoch in range(1, args.center_epochs + 1):
        model.train()
        order = torch.randperm(len(train_x), generator=generator)
        for start in range(0, len(order), 128):
            index = order[start : start + 128]
            loss = criterion(model(train_x[index]).squeeze(1), train_y[index])
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        model.eval()
        with torch.no_grad():
            validation_loss = float(criterion(model(tensors["validation"][0]).squeeze(1), tensors["validation"][1]))
        if best is None or validation_loss < best[1]:
            best = (epoch, validation_loss)
            best_state = {key: value.clone() for key, value in model.state_dict().items()}
    model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        train_accuracy = float(((model(train_x).squeeze(1) >= 0).float() == train_y).float().mean())
        test_x, test_y = tensors["test"]
        predicted = (model(test_x).squeeze(1) >= 0).float()
    majority = float(train_y.mean() >= 0.5)
    return {
        "bits": int(len(values)),
        "window": window,
        "ones_fraction": float(values.mean()),
        "test_bits": int(len(test_y)),
        "best_epoch": best[0],
        "train_accuracy": train_accuracy,
        "test_accuracy": float((predicted == test_y).float().mean()),
        "majority_accuracy": float((test_y == majority).float().mean()),
        "previous_bit_accuracy": float((test_x[:, -1] == test_y).float().mean()),
    }


def save_figures(output, results, gol_examples, rule_examples, center):
    figure, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
    for axis, (title, item) in zip(axes, (("Game of Life 20 × 20", results["game_of_life"]),
                                          ("Rule 30, 64 celule", results["rule_30"]))):
        ks = [int(k) for k in item]
        for method, label, style in (("nn", "NN", "o-"), ("unchanged", "grilă neschimbată", "s--"),
                                     ("majority_cell", "valoarea majoritară", "^:")):
            axis.plot(ks, [item[str(k)][method]["accuracy"] for k in ks], style, label=label)
        axis.plot(ks, [item[str(k)]["nn"]["exact_grid_accuracy"] for k in ks], "o-",
                  color="tab:purple", label="NN: grile complet corecte")
        axis.set_xscale("log", base=2)
        axis.set_xticks(ks, [str(k) for k in ks])
        axis.set_xlabel("k (pași săriți)")
        axis.set_title(title)
        axis.set_ylim(0, 1.02)
        axis.grid(alpha=0.3)
    axes[0].set_ylabel("acuratețe pe test")
    axes[1].legend(loc="lower left", fontsize=8)
    figure.tight_layout()
    figure.savefig(output / "horizon.png", dpi=150)
    plt.close(figure)

    ks = list(gol_examples)
    figure, axes = plt.subplots(3, len(ks), figsize=(2.6 * len(ks), 7.6))
    for column, k in enumerate(ks):
        example = gol_examples[k]
        truth, prediction = np.asarray(example["truth"]), np.asarray(example["prediction"])
        axes[0, column].imshow(truth, cmap="gray_r", vmin=0, vmax=1)
        axes[0, column].set_title(f"k={k}: simulator", fontsize=9)
        axes[1, column].imshow(prediction, cmap="gray_r", vmin=0, vmax=1)
        axes[1, column].set_title("NN", fontsize=9)
        axes[2, column].imshow(truth != prediction, cmap="Reds", vmin=0, vmax=1)
        axes[2, column].set_title(f"{int((truth != prediction).sum())} celule greșite", fontsize=9)
        for row in range(3):
            axes[row, column].set_xticks([])
            axes[row, column].set_yticks([])
    figure.tight_layout()
    figure.savefig(output / "examples-game-of-life.png", dpi=150)
    plt.close(figure)

    figure, axes = plt.subplots(len(rule_examples), 1, figsize=(8, 0.9 * len(rule_examples) + 0.6))
    for axis, (k, example) in zip(np.atleast_1d(axes), rule_examples.items()):
        truth, prediction = np.asarray(example["truth"]), np.asarray(example["prediction"])
        axis.imshow(np.stack([truth, prediction, truth != prediction]), cmap="gray_r", vmin=0, vmax=1,
                    aspect="auto")
        axis.set_yticks([0, 1, 2], ["simulator", "NN", "erori"], fontsize=7)
        axis.set_xticks([])
        axis.set_title(f"k={k}: {int((truth != prediction).sum())} / {truth.size} celule greșite", fontsize=8)
    figure.tight_layout()
    figure.savefig(output / "examples-rule-30.png", dpi=150)
    plt.close(figure)

    figure, axis = plt.subplots(figsize=(6, 3.4))
    names = ["MLP (din ultimii biți)", "clasa majoritară", "bitul anterior"]
    values = [center["test_accuracy"], center["majority_accuracy"], center["previous_bit_accuracy"]]
    axis.bar(names, values, color=["tab:blue", "tab:gray", "tab:gray"])
    axis.axhline(0.5, color="black", linestyle=":", linewidth=1)
    axis.set_ylim(0, 1)
    axis.set_ylabel("acuratețe pe ultimii 15% din biți")
    axis.set_title("Coloana centrală Rule 30")
    for index, value in enumerate(values):
        axis.text(index, value + 0.02, f"{value:.1%}", ha="center")
    figure.tight_layout()
    figure.savefig(output / "center-column.png", dpi=150)
    plt.close(figure)


def write_report(output, summary, results, center):
    def table(item):
        lines = [
            "| k | NN: acuratețe | NN: celule care se schimbă | NN: grile complet corecte | "
            "Grilă neschimbată | Valoarea majoritară | Parametri | Epoca aleasă |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for k, row in item.items():
            lines.append(
                f"| {k} | {row['nn']['accuracy']:.2%} | {row['nn']['changing_cell_accuracy']:.2%} | "
                f"{row['nn']['exact_grid_accuracy']:.2%} | {row['unchanged']['accuracy']:.2%} | "
                f"{row['majority_cell']['accuracy']:.2%} | {row['parameters']} | {row['best_epoch']} |"
            )
        return lines

    lines = [
        "# Morphix — L11: predicție directă peste k generații",
        "",
        "## Întrebarea",
        "",
        "Modelul L11 inițial învață un singur pas și atinge 100%. Aici rețeaua trebuie să sară direct "
        "de la generația t la t + k, fără pașii intermediari. Fiecare rețea are exact câmpul receptiv "
        "necesar (k blocuri de convoluții de lățime 3), deci informația există în intrare.",
        "",
        "## Date",
        "",
        f"- Game of Life: `{summary['datasets']['game_of_life']['path']}`, 200 de simulări 20 × 20, "
        "50 de tranziții fiecare, separare 70/15/15 pe simulări. Perechile (t, t + k) rămân în aceeași simulare.",
        f"- Rule 30: `{summary['datasets']['rule_30']['path']}`, {summary['datasets']['rule_30']['simulations']} "
        f"de rânduri aleatorii de {summary['datasets']['rule_30']['columns']} celule, "
        f"{summary['datasets']['rule_30']['steps']} tranziții fiecare, aceeași separare.",
        f"- Coloana centrală Rule 30: `{summary['datasets']['center']['path']}`, {center['bits']} de biți "
        "pornind de la o singură celulă vie.",
        "",
        "## Game of Life",
        "",
        f"Lățime {summary['width']} canale, Adam {summary['learning_rate']}, batch {summary['batch_size']}, "
        f"{summary['epochs']} epoci, augmentare cu cele 8 simetrii ale grilei. Epoca aleasă după validare.",
        "",
        *table(results["game_of_life"]),
        "",
        "## Rule 30",
        "",
        f"Aceeași arhitectură în 1D, batch {summary['rule_batch_size']}, fără augmentare "
        "(Rule 30 nu este simetrică stânga-dreapta).",
        "",
        *table(results["rule_30"]),
        "",
        "![Acuratețea în funcție de k](horizon.png)",
        "",
        "![Exemple Game of Life](examples-game-of-life.png)",
        "",
        "![Exemple Rule 30](examples-rule-30.png)",
        "",
        "## Coloana centrală Rule 30",
        "",
        f"Un MLP primește ultimii {center['window']} biți ai coloanei centrale și prezice bitul următor. "
        "Primii 70% dintre biți sunt pentru antrenare, următorii 15% pentru validare, ultimii 15% pentru test.",
        "",
        "| Metodă | Acuratețe pe test |",
        "| --- | ---: |",
        f"| MLP | {center['test_accuracy']:.2%} |",
        f"| Clasa majoritară | {center['majority_accuracy']:.2%} |",
        f"| Bitul anterior | {center['previous_bit_accuracy']:.2%} |",
        "",
        f"Pe antrenare MLP-ul ajunge la {center['train_accuracy']:.2%}. Proporția de 1 în coloană: "
        f"{center['ones_fraction']:.2%}.",
        "",
        "![Coloana centrală](center-column.png)",
        "",
        "## Interpretare",
        "",
        "La k = 1 regula locală se învață complet pentru ambele automate. Pe măsură ce k crește, "
        "numărul configurațiilor posibile din câmpul receptiv crește exponențial, iar rețeaua trebuie "
        "să compună regula de k ori. Tabelele arată unde începe să greșească fiecare automat. "
        "Pentru coloana centrală Rule 30, trecutul coloanei singur nu este suficient: o acuratețe "
        "apropiată de 50% pe test înseamnă că modelul nu a găsit o regularitate care să generalizeze, "
        "în acord cu caracterul pseudo-aleator discutat în problemele Rule 30 Prize. Nu este o "
        "demonstrație matematică.",
        "",
        "## Limite",
        "",
        "O singură antrenare pe fiecare k (seed fix), o singură arhitectură și un buget fix de epoci. "
        "Un model mai mare sau mai multe date ar putea împinge limitele mai departe.",
        "",
        "SHA-256: " + ", ".join(f"{name} `{item['sha256']}`" for name, item in summary["datasets"].items()) + ".",
        f"Versiuni: Python {summary['versions']['python']}, PyTorch {summary['versions']['torch']}. "
        f"Durată: {summary['duration_seconds']:.0f} secunde.",
        "",
    ]
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run(args):
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(args.threads)
    torch.use_deterministic_algorithms(True)
    started = time.perf_counter()
    gol_metadata, gol = load_frames(args.game_of_life, "Game of Life")
    rule_metadata, rule = load_frames(args.rule_30, "Rule 30")
    rule = {split: frames[:, :, 0, :] for split, frames in rule.items()}
    _, center_values = load_center_column(args.center_column)

    results, examples = {}, {}
    results["game_of_life"], examples["game_of_life"] = run_jumps(
        "Game of Life", gol, args.gol_k, args, 2, augment=gol_metadata["rows"] == gol_metadata["columns"])
    rule_args = argparse.Namespace(**{**vars(args), "batch_size": args.rule_batch_size})
    results["rule_30"], examples["rule_30"] = run_jumps("Rule 30", rule, args.rule_k, rule_args, 1, augment=False)
    center = center_column(center_values, args, args.window)
    print(f"Rule 30 center column: MLP {center['test_accuracy']:.3f}, majority {center['majority_accuracy']:.3f}")

    def describe(path, extra=None):
        return {"path": Path(path).name, "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
                **(extra or {})}

    summary = {
        "datasets": {
            "game_of_life": describe(args.game_of_life),
            "rule_30": describe(args.rule_30, {key: rule_metadata[key] for key in ("simulations", "steps", "columns")}),
            "center": describe(args.center_column),
        },
        "width": args.width,
        "learning_rate": args.learning_rate,
        "batch_size": args.batch_size,
        "rule_batch_size": args.rule_batch_size,
        "epochs": args.epochs,
        "seed": args.seed,
        "versions": {"python": platform.python_version(), "torch": torch.__version__},
    }
    save_figures(output, results, examples["game_of_life"], examples["rule_30"], center)
    summary["duration_seconds"] = time.perf_counter() - started
    (output / "metrics.json").write_text(
        json.dumps({"summary": summary, "results": results, "center_column": center}, indent=2),
        encoding="utf-8",
    )
    (output / "examples.json").write_text(json.dumps(examples), encoding="utf-8")
    write_report(output, summary, results, center)
    print(f"Report: {output / 'report.md'}")
    return results, center


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--game-of-life", default=ROOT / "data" / "game-of-life.jsonl")
    parser.add_argument("--rule-30", default=ROOT / "data" / "rule-30.jsonl")
    parser.add_argument("--center-column", default=ROOT / "data" / "rule-30-center.jsonl")
    parser.add_argument("--output", default=ROOT / "results" / "horizon")
    parser.add_argument("--gol-k", type=int, nargs="+", default=[1, 2, 4, 8])
    parser.add_argument("--rule-k", type=int, nargs="+", default=[1, 2, 4, 8, 16])
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--center-epochs", type=int, default=40)
    parser.add_argument("--window", type=int, default=32)
    parser.add_argument("--width", type=int, default=48)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--rule-batch-size", type=int, default=256)
    parser.add_argument("--learning-rate", type=float, default=2e-3)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=8)
    args = parser.parse_args(argv)
    if min(args.gol_k + args.rule_k) < 1 or args.window < 1 or args.epochs < 1:
        parser.error("k, window and epochs must be positive")
    return args


if __name__ == "__main__":
    run(parse_arguments())
