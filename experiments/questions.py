"""L11 extension: answer the CelLab questions for Game of Life from the initial world only.

The labels are produced by the Morphix analyzer (``backend/src/bin/export_questions.rs``).
The network sees only generation 0 and predicts, for a horizon of N steps:

* the regime: extinct / still / oscillating / unsettled (questions 2, 3 and 5);
* the number of live cells after N steps (question 4);
* the generation where the repetition starts, when there is one (questions 2 and 5).

The exact analyzer stays the reference: the experiment measures how much of the long-term
behaviour a network can guess without simulating.
"""

import argparse
import csv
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

ROOT = Path(__file__).resolve().parent
SPLITS = ("train", "validation", "test")
REGIMES = ("extinct", "still", "oscillating", "unsettled")
REGIME_LABELS = {
    "extinct": "dispare",
    "still": "stabilă",
    "oscillating": "oscilează",
    "unsettled": "nestabilizată",
}
QUESTION_IDS = ("state_after_n", "stable_from", "empty_occurs", "count_alive", "cycle")


def load_questions(path):
    """Read the JSONL export and check that every answer agrees with its regime."""
    with Path(path).open(encoding="utf-8") as source:
        metadata = json.loads(next(source))
        automaton = metadata.get("automaton", {})
        if (
            metadata.get("kind") != "metadata"
            or metadata.get("format_version") != 1
            or metadata.get("task") != "questions"
            or tuple(metadata.get("regimes", ())) != REGIMES
        ):
            raise ValueError("Unsupported question dataset format")
        if (
            automaton.get("name") != "Game of Life"
            or automaton["boundary"]["kind"] != "fixed"
            or automaton["boundary"]["state"]["type_id"] != 0
        ):
            raise ValueError("This experiment expects Game of Life with dead boundaries")
        rows, columns, horizon = (metadata[key] for key in ("rows", "columns", "horizon"))
        columns_by_split = {split: {key: [] for key in (
            "world_id", "seed", "density", "grid", "regime", "count", "settle", "period",
            "final",
        )} for split in SPLITS}
        seen_ids, seen_seeds = set(), set()
        for line_number, line in enumerate(source, start=2):
            record = json.loads(line)
            split = record.get("split")
            if record.get("kind") != "world" or split not in SPLITS:
                raise ValueError(f"Line {line_number}: invalid world or split")
            if record["world_id"] in seen_ids or record["seed"] in seen_seeds:
                raise ValueError(f"Line {line_number}: repeated world ID or seed")
            seen_ids.add(record["world_id"])
            seen_seeds.add(record["seed"])
            grid = np.asarray(record["initial"], dtype=np.uint8)
            if grid.shape != (rows, columns) or not np.isin(grid, [0, 1]).all():
                raise ValueError(f"Line {line_number}: invalid initial grid")
            answers = {item["id"]: item["answer"] for item in record["questions"]}
            if tuple(item["id"] for item in record["questions"]) != QUESTION_IDS:
                raise ValueError(f"Line {line_number}: unexpected questions")
            cycle = answers["cycle"]["cycle"]
            empty_at = answers["empty_occurs"]["found_at"]
            final = np.asarray(answers["state_after_n"]["grid"], dtype=np.uint8)
            expected = (
                "extinct" if empty_at is not None
                else "unsettled" if cycle is None
                else "still" if cycle["period"] == 1
                else "oscillating"
            )
            stable = answers["stable_from"]["generation"]
            if (
                record["regime"] != expected
                or final.shape != (rows, columns)
                or int(final.sum()) != answers["count_alive"]["count"]
                or (stable is not None) != (cycle is not None and cycle["period"] == 1)
            ):
                raise ValueError(f"Line {line_number}: answers do not agree with the regime")
            target = columns_by_split[split]
            target["world_id"].append(record["world_id"])
            target["seed"].append(record["seed"])
            target["density"].append(record["density"])
            target["grid"].append(grid)
            target["regime"].append(REGIMES.index(record["regime"]))
            target["count"].append(answers["count_alive"]["count"])
            target["settle"].append(np.nan if cycle is None else cycle["first_generation"])
            target["period"].append(0 if cycle is None else cycle["period"])
            target["final"].append(final)
    counts = {split: len(columns_by_split[split]["world_id"]) for split in SPLITS}
    if (
        seen_ids != set(range(metadata["worlds"]))
        or counts != metadata["split_counts"]
        or any(count == 0 for count in counts.values())
    ):
        raise ValueError("Dataset is incomplete or its split counts do not match the metadata")
    data = {}
    for split, values in columns_by_split.items():
        data[split] = {
            "world_id": np.asarray(values["world_id"]),
            "seed": np.asarray(values["seed"]),
            "density": np.asarray(values["density"], dtype=np.float64),
            "grid": np.stack(values["grid"]),
            "regime": np.asarray(values["regime"], dtype=np.int64),
            "count": np.asarray(values["count"], dtype=np.float32),
            "settle": np.asarray(values["settle"], dtype=np.float32),
            "period": np.asarray(values["period"], dtype=np.int64),
            "final": np.stack(values["final"]),
        }
    return metadata, data


def local_statistics(grids):
    """Share of dead and live cells having 0..8 live neighbours (dead exterior): 18 features."""
    grids = np.asarray(grids, dtype=np.int64)
    padded = np.pad(grids, ((0, 0), (1, 1), (1, 1)))
    rows, columns = grids.shape[1:]
    neighbors = sum(
        padded[:, 1 + dr : 1 + dr + rows, 1 + dc : 1 + dc + columns]
        for dr in (-1, 0, 1)
        for dc in (-1, 0, 1)
        if (dr, dc) != (0, 0)
    )
    features = []
    for state in (0, 1):
        mask = grids == state
        for count in range(9):
            features.append(((neighbors == count) & mask).mean(axis=(1, 2)))
    return np.stack(features, axis=1).astype(np.float32)


def symmetries(grids, square):
    """The 8 (or 4 for rectangles) symmetries of the grid; Game of Life is invariant to them."""
    results = []
    for flip in (False, True):
        current = torch.flip(grids, dims=(-1,)) if flip else grids
        for turns in range(4 if square else 2):
            results.append(torch.rot90(current, 2 * turns if not square else turns, dims=(-2, -1)))
    return results


class QuestionNet(nn.Module):
    """Dilated CNN with a global summary; heads for regime, live count and settling time."""

    def __init__(self, width=64):
        super().__init__()
        layers, channels = [], 2
        for dilation in (1, 1, 2, 4, 8, 1):
            layers += [
                nn.Conv2d(channels, width, 3, padding=dilation, dilation=dilation),
                nn.BatchNorm2d(width),
                nn.ReLU(),
            ]
            channels = width
        self.features = nn.Sequential(*layers)
        self.trunk = nn.Sequential(nn.Linear(2 * width, 128), nn.ReLU(), nn.Dropout(0.2))
        self.regime = nn.Linear(128, len(REGIMES))
        self.count = nn.Linear(128, 1)
        self.settle = nn.Linear(128, 1)

    def forward(self, grids):
        # The constant channel is zero-padded, so convolutions can see the dead border.
        features = self.features(torch.stack([grids, torch.ones_like(grids)], dim=1))
        summary = self.trunk(torch.cat([features.mean((2, 3)), features.amax((2, 3))], dim=1))
        return self.regime(summary), self.count(summary).squeeze(1), self.settle(summary).squeeze(1)


class StatisticsNet(nn.Module):
    """Baseline: the same three heads, from 18 neighbourhood statistics instead of the grid."""

    def __init__(self):
        super().__init__()
        self.trunk = nn.Sequential(nn.Linear(18, 64), nn.ReLU(), nn.Linear(64, 64), nn.ReLU())
        self.regime = nn.Linear(64, len(REGIMES))
        self.count = nn.Linear(64, 1)
        self.settle = nn.Linear(64, 1)

    def forward(self, features):
        summary = self.trunk(features)
        return self.regime(summary), self.count(summary).squeeze(1), self.settle(summary).squeeze(1)


def losses(outputs, regime, count, settle, horizon):
    logits, count_out, settle_out = outputs
    settled = ~torch.isnan(settle)
    regime_loss = nn.functional.cross_entropy(logits, regime)
    count_loss = nn.functional.smooth_l1_loss(count_out, count / 10)
    settle_loss = (
        nn.functional.smooth_l1_loss(settle_out[settled], settle[settled] / horizon)
        if settled.any() else torch.zeros(())
    )
    return regime_loss + count_loss + settle_loss, regime_loss


def tensors(split_data, features=False):
    inputs = (
        torch.from_numpy(local_statistics(split_data["grid"]))
        if features else torch.from_numpy(split_data["grid"].astype(np.float32))
    )
    return (
        inputs,
        torch.from_numpy(split_data["regime"]),
        torch.from_numpy(split_data["count"]),
        torch.from_numpy(split_data["settle"]),
    )


@torch.no_grad()
def predict(model, inputs, horizon, square=True, grid_model=True, batch_size=512):
    """Probabilities, live count and settling time; grid models average all symmetries."""
    model.eval()
    probabilities, counts, settles = [], [], []
    for start in range(0, len(inputs), batch_size):
        batch = inputs[start : start + batch_size]
        views = symmetries(batch, square) if grid_model else [batch]
        outputs = [model(view) for view in views]
        probabilities.append(torch.stack([o[0].softmax(1) for o in outputs]).mean(0))
        counts.append(torch.stack([o[1] for o in outputs]).mean(0) * 10)
        settles.append(torch.stack([o[2] for o in outputs]).mean(0) * horizon)
    return (
        torch.cat(probabilities).numpy(),
        torch.cat(counts).clamp(min=0).numpy(),
        torch.cat(settles).clamp(0, horizon).numpy(),
    )


def regime_metrics(true, predicted):
    confusion = np.zeros((len(REGIMES), len(REGIMES)), dtype=np.int64)
    np.add.at(confusion, (true, predicted), 1)
    per_class = {}
    for index, name in enumerate(REGIMES):
        tp = confusion[index, index]
        support = confusion[index].sum()
        predicted_count = confusion[:, index].sum()
        precision = tp / predicted_count if predicted_count else 0.0
        recall = tp / support if support else 0.0
        per_class[name] = {
            "precision": float(precision),
            "recall": float(recall),
            "f1": float(2 * precision * recall / (precision + recall)) if precision + recall else 0.0,
            "support": int(support),
        }
    extinct_true, extinct_predicted = true == 0, predicted == 0
    settled_true, settled_predicted = true != 3, predicted != 3
    return {
        "accuracy": float((true == predicted).mean()),
        "macro_f1": float(np.mean([item["f1"] for item in per_class.values()])),
        "per_class": per_class,
        "confusion": confusion.tolist(),
        "extinct_accuracy": float((extinct_true == extinct_predicted).mean()),
        "settled_accuracy": float((settled_true == settled_predicted).mean()),
    }


def regression_metrics(true, predicted):
    mask = ~np.isnan(true)
    true, predicted = true[mask].astype(np.float64), predicted[mask].astype(np.float64)
    error = predicted - true
    variance = ((true - true.mean()) ** 2).sum()
    return {
        "examples": int(mask.sum()),
        "mae": float(np.abs(error).mean()),
        "rmse": float(np.sqrt((error ** 2).mean())),
        "r2": float(1 - (error ** 2).sum() / variance) if variance else 0.0,
    }


def evaluate(true_split, probabilities, count, settle):
    predicted = probabilities.argmax(1)
    result = {
        "regime": regime_metrics(true_split["regime"], predicted),
        "count_alive": regression_metrics(true_split["count"], count),
        "settle_generation": regression_metrics(true_split["settle"], settle),
        "by_density": {},
    }
    for density in sorted(set(true_split["density"].tolist())):
        mask = true_split["density"] == density
        result["by_density"][f"{density:.1f}"] = float(
            (true_split["regime"][mask] == predicted[mask]).mean()
        )
    return result


def fit(model, train, validation, args, horizon, grid_model, square):
    generator = torch.Generator().manual_seed(args.seed)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.learning_rate, weight_decay=1e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)
    history, best, best_state = [], None, None
    inputs, regime, count, settle = train
    for epoch in range(1, args.epochs + 1):
        model.train()
        order = torch.randperm(len(inputs), generator=generator)
        total, batches = 0.0, 0
        for start in range(0, len(order), args.batch_size):
            index = order[start : start + args.batch_size]
            batch = inputs[index]
            if grid_model:
                # Labels are invariant to rotations and reflections of the square world.
                views = symmetries(batch, square)
                batch = views[int(torch.randint(len(views), (1,), generator=generator))]
            loss, _ = losses(model(batch), regime[index], count[index], settle[index], horizon)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            total += loss.item()
            batches += 1
        scheduler.step()
        model.eval()
        with torch.no_grad():
            outputs = model(validation[0])
            validation_loss, _ = losses(outputs, *validation[1:], horizon)
            accuracy = float((outputs[0].argmax(1) == validation[1]).float().mean())
        history.append({
            "epoch": epoch,
            "train_loss": total / batches,
            "validation_loss": float(validation_loss),
            "validation_accuracy": accuracy,
        })
        if best is None or float(validation_loss) < best["validation_loss"]:
            best = history[-1]
            best_state = {key: value.clone() for key, value in model.state_dict().items()}
        print(
            f"epoch {epoch:2d}: train {total / batches:.4f}, "
            f"validation {float(validation_loss):.4f}, accuracy {accuracy:.3f}"
        )
    model.load_state_dict(best_state)
    return history, best["epoch"]


def lookup_baseline(data):
    """Majority regime and mean answers per initial density, learnt from the training set."""
    train = data["train"]
    table = {}
    for density in sorted(set(train["density"].tolist())):
        mask = train["density"] == density
        probabilities = np.bincount(train["regime"][mask], minlength=len(REGIMES)) / mask.sum()
        table[density] = (
            probabilities,
            float(train["count"][mask].mean()),
            float(np.nanmean(train["settle"][mask])),
        )
    test = data["test"]
    rows = [table[density] for density in test["density"]]
    return (
        np.stack([row[0] for row in rows]),
        np.asarray([row[1] for row in rows]),
        np.asarray([row[2] for row in rows]),
    )


def majority_baseline(data):
    train, size = data["train"], len(data["test"]["regime"])
    probabilities = np.bincount(train["regime"], minlength=len(REGIMES)) / len(train["regime"])
    return (
        np.tile(probabilities, (size, 1)),
        np.full(size, train["count"].mean()),
        np.full(size, np.nanmean(train["settle"])),
    )


def grid_text(grid):
    return ["".join(str(int(value)) for value in row) for row in grid]


def save_figures(output, history, metrics, data, probabilities):
    figure, axes = plt.subplots(1, 2, figsize=(11, 4))
    epochs = [row["epoch"] for row in history]
    axes[0].plot(epochs, [row["train_loss"] for row in history], label="antrenare")
    axes[0].plot(epochs, [row["validation_loss"] for row in history], label="validare")
    axes[0].set_xlabel("epoca")
    axes[0].set_ylabel("loss total")
    axes[0].legend()
    axes[1].plot(epochs, [row["validation_accuracy"] for row in history], color="tab:green")
    axes[1].set_xlabel("epoca")
    axes[1].set_ylabel("acuratețe regim (validare)")
    figure.tight_layout()
    figure.savefig(output / "training.png", dpi=150)
    plt.close(figure)

    confusion = np.asarray(metrics["cnn"]["regime"]["confusion"], dtype=np.float64)
    normalized = confusion / confusion.sum(1, keepdims=True).clip(min=1)
    figure, axis = plt.subplots(figsize=(5.5, 4.6))
    axis.imshow(normalized, cmap="Blues", vmin=0, vmax=1)
    labels = [REGIME_LABELS[name] for name in REGIMES]
    axis.set_xticks(range(4), labels, rotation=20)
    axis.set_yticks(range(4), labels)
    axis.set_xlabel("prezis de CNN")
    axis.set_ylabel("răspunsul analizorului")
    for row in range(4):
        for column in range(4):
            axis.text(column, row, f"{int(confusion[row, column])}", ha="center", va="center",
                      color="white" if normalized[row, column] > 0.5 else "black")
    figure.tight_layout()
    figure.savefig(output / "confusion.png", dpi=150)
    plt.close(figure)

    test = data["test"]
    chosen = [int(np.flatnonzero(test["regime"] == index)[0]) for index in range(4)
              if (test["regime"] == index).any()]
    figure, axes = plt.subplots(2, len(chosen), figsize=(3.2 * len(chosen), 6.4))
    for column, index in enumerate(chosen):
        predicted = int(probabilities[index].argmax())
        axes[0, column].imshow(test["grid"][index], cmap="gray_r", vmin=0, vmax=1)
        axes[0, column].set_title(
            f"lumea {test['world_id'][index]}\nadevărat: {REGIME_LABELS[REGIMES[test['regime'][index]]]}"
            f"\nCNN: {REGIME_LABELS[REGIMES[predicted]]} ({probabilities[index, predicted]:.0%})",
            fontsize=9,
        )
        axes[1, column].imshow(test["final"][index], cmap="gray_r", vmin=0, vmax=1)
        axes[1, column].set_title(f"după N: {int(test['count'][index])} celule vii", fontsize=9)
        for row in range(2):
            axes[row, column].set_xticks([])
            axes[row, column].set_yticks([])
    figure.tight_layout()
    figure.savefig(output / "examples.png", dpi=150)
    plt.close(figure)


def write_report(output, summary, metrics, history_best):
    def row(name, item):
        regime = item["regime"]
        return (
            f"| {name} | {regime['accuracy']:.2%} | {regime['macro_f1']:.3f} | "
            f"{regime['extinct_accuracy']:.2%} | {regime['settled_accuracy']:.2%} | "
            f"{item['count_alive']['mae']:.2f} | {item['settle_generation']['mae']:.1f} |"
        )

    cnn = metrics["cnn"]
    lines = [
        "# Morphix — L11: răspunsuri la întrebări direct din starea inițială",
        "",
        "## Obiectiv",
        "",
        f"Pentru Game of Life pe {summary['rows']} × {summary['columns']} cu exterior mort, rețeaua vede "
        f"numai generația 0 și estimează răspunsurile analizorului exact pentru N = {summary['horizon']}:",
        "",
        "- regimul: dispare complet / devine stabilă / oscilează / nu s-a stabilizat până la N "
        "(întrebările 2, 3 și 5);",
        "- numărul de celule vii după N pași (întrebarea 4);",
        "- generația în care începe repetiția, când există (întrebările 2 și 5).",
        "",
        "Etichetele sunt produse de `backend::analysis::analyze`, același cod folosit de "
        "`POST /simulations/{id}/analyze`. Fiecare înregistrare din dataset conține și textul "
        "celor 5 întrebări, cu răspunsurile lor.",
        "",
        "## Dataset",
        "",
        f"- {summary['worlds']} lumi aleatorii, densități inițiale {summary['densities']}, "
        f"seed-uri {summary['base_seed']}–{summary['base_seed'] + summary['worlds'] - 1}.",
        "- Separare 70% / 15% / 15% pe lumi, cu seed-uri distincte.",
        "",
        "| Set | Lumi | Dispare | Stabilă | Oscilează | Nestabilizată |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for split in SPLITS:
        counts = summary["regime_counts"][split]
        lines.append(f"| {split} | {sum(counts.values())} | " + " | ".join(
            str(counts[name]) for name in REGIMES) + " |")
    lines += [
        "",
        "## Modele",
        "",
        f"- **CNN**: 6 convoluții 3×3 (dilatări 1, 1, 2, 4, 8, 1; {summary['width']} canale, "
        "BatchNorm), medie și maxim global, apoi trei ieșiri. Un canal constant marchează marginea. "
        f"{summary['parameters']['cnn']} parametri. Antrenare cu rotiri/oglindiri aleatorii, "
        "deoarece regulile și grila pătrată sunt simetrice; la evaluare se face media pe cele 8 simetrii.",
        "- **Statistici locale + MLP**: aceleași trei ieșiri, din 18 valori: proporția celulelor "
        "moarte și vii cu 0…8 vecini vii.",
        "- **Tabel pe densitate**: regimul majoritar și mediile din antrenare pentru fiecare densitate.",
        "- **Clasa majoritară**: același răspuns pentru toate lumile.",
        "",
        f"Adam, learning rate {summary['learning_rate']}, cosine annealing, batch {summary['batch_size']}, "
        f"{summary['epochs']} epoci, seed {summary['seed']}. Epoca aleasă după loss-ul de validare: "
        f"{history_best}. Testul este folosit o singură dată, la final.",
        "",
        "## Rezultate pe test",
        "",
        "| Metodă | Acuratețe regim | Macro-F1 | „Dispare?” | „Se stabilizează până la N?” | "
        "MAE celule vii | MAE generația repetiției |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        row("CNN", cnn),
        row("Statistici locale + MLP", metrics["statistics_mlp"]),
        row("Tabel pe densitate", metrics["density_table"]),
        row("Clasa majoritară", metrics["majority"]),
        "",
        "Recall pe clase pentru CNN: " + ", ".join(
            f"{REGIME_LABELS[name]} {cnn['regime']['per_class'][name]['recall']:.1%}" for name in REGIMES
        ) + ".",
        "",
        "Acuratețea CNN pe densități: " + ", ".join(
            f"{density}: {value:.1%}" for density, value in cnn["by_density"].items()) + ".",
        "",
        "![Antrenare](training.png)",
        "",
        "![Matrice de confuzie](confusion.png)",
        "",
        "![Exemple](examples.png)",
        "",
        "Exemplele sunt primele lumi de test din fiecare regim, alese fără a privi predicția.",
        "",
        "## Interpretare",
        "",
        "Spre deosebire de un singur pas, aici răspunsul depinde de toată evoluția: interacțiuni "
        "aflate departe se pot întâlni după zeci de generații. Rețeaua învață tendințe utile "
        "(mai ales dacă lumea dispare sau se stabilizează), dar nu înlocuiește replay-ul exact. "
        "De aceea aplicația răspunde la întrebări prin analizorul determinist, iar NN-ul rămâne "
        "o estimare rapidă, comparată cu răspunsul exact.",
        "",
        "## Limite",
        "",
        f"Un singur automat, o singură dimensiune și orizontul N = {summary['horizon']}. „Nestabilizată” "
        "înseamnă fără repetiție până la N, nu „niciodată”. O singură antrenare (seed fix); "
        "diferențele mici între metode trebuie citite cu prudență.",
        "",
        f"SHA-256 dataset: `{summary['dataset_sha256']}`.",
        f"Versiuni: Python {summary['versions']['python']}, PyTorch {summary['versions']['torch']}, "
        f"NumPy {summary['versions']['numpy']}. Durată: {summary['duration_seconds']:.0f} secunde.",
        "",
    ]
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run(args):
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(args.threads)
    torch.manual_seed(args.seed)
    torch.use_deterministic_algorithms(True)
    started = time.perf_counter()
    metadata, data = load_questions(args.dataset)
    horizon = metadata["horizon"]
    square = metadata["rows"] == metadata["columns"]

    model = QuestionNet(args.width)
    history, best_epoch = fit(
        model, tensors(data["train"]), tensors(data["validation"]), args, horizon, True, square
    )
    test_inputs = tensors(data["test"])[0]
    probabilities, count, settle = predict(model, test_inputs, horizon, square)
    metrics = {"cnn": evaluate(data["test"], probabilities, count, settle)}

    torch.manual_seed(args.seed)
    statistics_model = StatisticsNet()
    statistics_args = argparse.Namespace(**{**vars(args), "learning_rate": 3e-3})
    fit(statistics_model, tensors(data["train"], True), tensors(data["validation"], True),
        statistics_args, horizon, False, square)
    metrics["statistics_mlp"] = evaluate(
        data["test"],
        *predict(statistics_model, tensors(data["test"], True)[0], horizon, grid_model=False),
    )
    metrics["density_table"] = evaluate(data["test"], *lookup_baseline(data))
    metrics["majority"] = evaluate(data["test"], *majority_baseline(data))

    inference_started = time.perf_counter()
    predict(model, test_inputs, horizon, square)
    inference_ms = (time.perf_counter() - inference_started) * 1000 / len(test_inputs)

    dataset_hash = hashlib.sha256(Path(args.dataset).read_bytes()).hexdigest()
    summary = {
        "rows": metadata["rows"],
        "columns": metadata["columns"],
        "horizon": horizon,
        "worlds": metadata["worlds"],
        "densities": metadata["densities"],
        "base_seed": metadata["base_seed"],
        "regime_counts": {
            split: {name: int((data[split]["regime"] == index).sum()) for index, name in enumerate(REGIMES)}
            for split in SPLITS
        },
        "width": args.width,
        "parameters": {
            "cnn": sum(p.numel() for p in model.parameters()),
            "statistics_mlp": sum(p.numel() for p in statistics_model.parameters()),
        },
        "learning_rate": args.learning_rate,
        "batch_size": args.batch_size,
        "epochs": args.epochs,
        "seed": args.seed,
        "best_epoch": best_epoch,
        "inference_ms_per_world_with_8_symmetries": inference_ms,
        "dataset": str(Path(args.dataset).resolve()),
        "dataset_sha256": dataset_hash,
        "versions": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "numpy": np.__version__,
        },
    }
    with (output / "history.csv").open("w", newline="", encoding="utf-8") as target:
        writer = csv.DictWriter(target, fieldnames=list(history[0]))
        writer.writeheader()
        writer.writerows(history)
    torch.save({
        "state_dict": model.state_dict(),
        "width": args.width,
        "horizon": horizon,
        "rows": metadata["rows"],
        "columns": metadata["columns"],
        "dataset_sha256": dataset_hash,
        "regimes": REGIMES,
    }, output / "model.pt")
    test = data["test"]
    predictions = [
        {
            "world_id": int(test["world_id"][i]),
            "seed": int(test["seed"][i]),
            "density": float(test["density"][i]),
            "initial": grid_text(test["grid"][i]),
            "final": grid_text(test["final"][i]),
            "truth": {
                "regime": REGIMES[test["regime"][i]],
                "count_alive": int(test["count"][i]),
                "repetition_start": None if np.isnan(test["settle"][i]) else int(test["settle"][i]),
                "period": int(test["period"][i]) or None,
            },
            "prediction": {
                "regime": REGIMES[int(probabilities[i].argmax())],
                "probabilities": {name: round(float(probabilities[i, k]), 4) for k, name in enumerate(REGIMES)},
                "count_alive": round(float(count[i]), 2),
                "repetition_start": round(float(settle[i]), 1),
            },
        }
        for i in range(len(test["world_id"]))
    ]
    (output / "test-predictions.json").write_text(json.dumps(predictions), encoding="utf-8")
    summary["duration_seconds"] = time.perf_counter() - started
    (output / "metrics.json").write_text(
        json.dumps({"summary": summary, "metrics": metrics, "history": history}, indent=2),
        encoding="utf-8",
    )
    save_figures(output, history, metrics, data, probabilities)
    write_report(output, summary, metrics, best_epoch)
    print(f"Regime accuracy on test: CNN {metrics['cnn']['regime']['accuracy']:.3f}, "
          f"statistics {metrics['statistics_mlp']['regime']['accuracy']:.3f}, "
          f"density {metrics['density_table']['regime']['accuracy']:.3f}, "
          f"majority {metrics['majority']['regime']['accuracy']:.3f}")
    print(f"Report: {output / 'report.md'}")
    return metrics


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", default=ROOT / "data" / "game-of-life-questions.jsonl")
    parser.add_argument("--output", default=ROOT / "results" / "questions")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=2e-3)
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=8)
    args = parser.parse_args(argv)
    if args.epochs < 1 or args.batch_size < 1 or args.width < 1:
        parser.error("epochs, batch size and width must be positive")
    return args


if __name__ == "__main__":
    run(parse_arguments())
