import argparse
import hashlib
import json
import platform
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

ROOT = Path(__file__).resolve().parent
SPLITS = ("train", "validation", "test")
FAMILIES = {
    "life-like": {"bits": 18, "kernel": (3, 3)},
    "elementary": {"bits": 8, "kernel": (1, 3)},
}


def rule_bits(rule):
    family = rule.get("family") if isinstance(rule, dict) else None
    if family == "life-like":
        bits = [0] * 18
        for offset, key in ((0, "birth"), (9, "survival")):
            counts = rule.get(key)
            if not isinstance(counts, list) or any(type(k) is not int or not 0 <= k <= 8 for k in counts):
                raise ValueError(f"{key} must list neighbour counts 0..8")
            for k in counts:
                bits[offset + k] = 1
        return family, bits
    if family == "elementary":
        code = rule.get("code")
        if type(code) is not int or not 0 <= code <= 255:
            raise ValueError("code must be 0..255")
        return family, [(code >> pattern) & 1 for pattern in range(8)]
    raise ValueError("family must be life-like or elementary")


def rule_name(family, bits):
    if family == "elementary":
        return f"Rule {sum(bit << pattern for pattern, bit in enumerate(bits))}"
    digits = lambda part: "".join(str(k) for k, bit in enumerate(part) if bit)  # noqa: E731
    return f"B{digits(bits[:9])}/S{digits(bits[9:])}"


def bits_text(family, bits):
    text = "".join(str(int(bit)) for bit in bits)
    return text[::-1] if family == "elementary" else f"{text[:9]} {text[9:]}"


def reference_next(grid, bits, family):
    grid = np.asarray(grid, dtype=np.int64)
    bits = np.asarray(bits, dtype=np.uint8)
    padded = np.pad(grid, 1)
    rows, columns = grid.shape
    if family == "elementary":
        pattern = padded[1:-1, :-2] * 4 + grid * 2 + padded[1:-1, 2:]
        return bits[pattern]
    count = sum(padded[1 + dr:1 + dr + rows, 1 + dc:1 + dc + columns]
                for dr in (-1, 0, 1) for dc in (-1, 0, 1) if dr or dc)
    return np.where(grid == 1, bits[9 + count], bits[count])


def load_family(path, family):
    with Path(path).open(encoding="utf-8") as source:
        metadata = json.loads(next(source))
        if (metadata.get("kind") != "metadata" or metadata.get("format_version") != 1
                or metadata.get("task") != "next_generation_any_rule" or metadata.get("family") != family
                or metadata.get("rule_bits") != FAMILIES[family]["bits"]):
            raise ValueError(f"Expected a {family} dataset")
        shape = (metadata["steps"] + 1, metadata["rows"], metadata["columns"])
        data = {split: {"bits": [], "frames": [], "names": []} for split in SPLITS}
        seen = set()
        for line_number, line in enumerate(source, start=2):
            record = json.loads(line)
            if record.get("kind") != "simulation" or record.get("split") not in SPLITS:
                raise ValueError(f"Line {line_number}: invalid simulation record")
            if record["simulation_id"] in seen:
                raise ValueError(f"Line {line_number}: repeated simulation ID")
            seen.add(record["simulation_id"])
            record_family, bits = rule_bits(record["rule"])
            frames = np.asarray(record["generations"], dtype=np.uint8)
            if record_family != family or frames.shape != shape or not np.isin(frames, [0, 1]).all():
                raise ValueError(f"Line {line_number}: invalid rule or generations")
            name = rule_name(family, bits)
            if name != record["rule_name"]:
                raise ValueError(f"Line {line_number}: rule name {record['rule_name']} does not match its bits")
            if name in metadata["held_out_rules"] and record["split"] != "test":
                raise ValueError(f"Line {line_number}: a famous rule outside the test split")
            item = data[record["split"]]
            item["bits"].append(bits)
            item["frames"].append(frames)
            item["names"].append(name)
    if seen != set(range(metadata["simulations"])) or {
        split: len(item["frames"]) for split, item in data.items()
    } != metadata["split_counts"]:
        raise ValueError("Dataset is incomplete or its split counts do not match the metadata")
    rules = {split: set(item["names"]) for split, item in data.items()}
    if rules["train"] & (rules["validation"] | rules["test"]):
        raise ValueError("A rule appears in train and in validation or test")
    for item in data.values():
        item["bits"] = np.asarray(item["bits"], dtype=np.uint8)
        item["frames"] = np.stack(item["frames"])
    return metadata, data


class RuleNet(nn.Module):
    def __init__(self, bits, kernel, width):
        super().__init__()
        self.local = nn.Conv2d(1, width, kernel, padding=(kernel[0] // 2, kernel[1] // 2))
        self.rule1 = nn.Linear(bits, width, bias=False)
        self.mix = nn.Conv2d(width, width, 1)
        self.rule2 = nn.Linear(bits, width, bias=False)
        self.out = nn.Conv2d(width, 1, 1)

    def forward(self, grids, rules):
        hidden = F.relu(self.local(grids) + self.rule1(rules)[:, :, None, None])
        hidden = F.relu(self.mix(hidden) + self.rule2(rules)[:, :, None, None])
        return self.out(hidden)


def transitions(item):
    frames = torch.from_numpy(item["frames"]).float()
    count, steps = frames.shape[0], frames.shape[1] - 1
    inputs = frames[:, :-1].reshape(count * steps, 1, *frames.shape[2:])
    targets = frames[:, 1:].reshape(count * steps, 1, *frames.shape[2:])
    rules = torch.from_numpy(item["bits"]).float().repeat_interleave(steps, dim=0)
    return inputs, rules, targets


def dihedral(batch, index):
    if index >= 4:
        batch = batch.flip(-1)
    return torch.rot90(batch, index % 4, dims=(-2, -1))


def neighbourhoods(family):
    if family == "elementary":
        patterns = [[(p >> 2) & 1, (p >> 1) & 1, p & 1] for p in range(8)]
        return torch.tensor(patterns, dtype=torch.float32).reshape(8, 1, 1, 3)
    patterns = [[(p >> i) & 1 for i in range(9)] for p in range(512)]
    return torch.tensor(patterns, dtype=torch.float32).reshape(512, 1, 3, 3)


def neighbourhood_index(family):
    patches = neighbourhoods(family).flatten(1).long()
    if family == "elementary":
        return patches[:, 0] * 4 + patches[:, 1] * 2 + patches[:, 2]
    centre = patches[:, 4]
    return centre * 9 + patches.sum(1) - centre


def all_rules(family):
    count = 2 ** FAMILIES[family]["bits"]
    return ((np.arange(count)[:, None] >> np.arange(FAMILIES[family]["bits"])) & 1).astype(np.uint8)


@torch.inference_mode()
def wrong_neighbourhoods(model, family, bits, chunk=512):
    patches = neighbourhoods(family)
    local = F.conv2d(patches, model.local.weight, model.local.bias).flatten(1)
    decide = neighbourhood_index(family)
    mix_weight = model.mix.weight[:, :, 0, 0]
    out_weight = model.out.weight[0, :, 0, 0]
    rules = torch.as_tensor(np.asarray(bits), dtype=torch.float32)
    wrong = []
    for start in range(0, len(rules), chunk):
        part = rules[start:start + chunk]
        hidden = F.relu(local[None] + model.rule1(part)[:, None])
        hidden = F.relu(hidden @ mix_weight.T + model.mix.bias + model.rule2(part)[:, None])
        predicted = (hidden @ out_weight + model.out.bias) >= 0
        wrong.append((predicted != part[:, decide].bool()).sum(1))
    return torch.cat(wrong).numpy()


@torch.inference_mode()
def pair_metrics(model, item, batch_size=1024):
    inputs, rules, targets = transitions(item)
    correct_cells = exact_grids = 0
    for start in range(0, len(inputs), batch_size):
        predicted = (model(inputs[start:start + batch_size], rules[start:start + batch_size]) >= 0).float()
        same = predicted == targets[start:start + batch_size]
        correct_cells += int(same.sum())
        exact_grids += int(same.flatten(1).all(1).sum())
    return {"cell_accuracy": correct_cells / targets.numel(), "exact_grids": exact_grids / len(targets)}


def train_family(family, data, args):
    torch.manual_seed(args.seed)
    generator = torch.Generator().manual_seed(args.seed)
    spec = FAMILIES[family]
    model = RuleNet(spec["bits"], spec["kernel"], args.width)
    inputs, rules, targets = transitions(data["train"])
    batches = (len(inputs) + args.batch_size - 1) // args.batch_size
    optimizer = torch.optim.Adam(model.parameters(), lr=args.learning_rate)
    schedule = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, max_lr=args.learning_rate, total_steps=args.epochs * batches)
    validation_rules = np.unique(data["validation"]["bits"], axis=0)
    best, history = None, []
    for epoch in range(1, args.epochs + 1):
        model.train()
        order = torch.randperm(len(inputs), generator=generator)
        total = 0.0
        for start in range(0, len(inputs), args.batch_size):
            index = order[start:start + args.batch_size]
            grids, target = inputs[index], targets[index]
            if family == "life-like":
                turn = int(torch.randint(8, (1,), generator=generator))
                grids, target = dihedral(grids, turn), dihedral(target, turn)
            loss = F.binary_cross_entropy_with_logits(model(grids, rules[index]), target)
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            schedule.step()
            total += loss.item() * len(index)
        model.eval()
        wrong = wrong_neighbourhoods(model, family, validation_rules)
        row = {"epoch": epoch, "train_loss": total / len(inputs),
               "validation_exact_rules": int((wrong == 0).sum()), "validation_rules": len(validation_rules),
               "validation_wrong_neighbourhoods": int(wrong.sum())}
        history.append(row)
        print(f"{family} epoch {epoch}: loss {row['train_loss']:.5f}, validation rules exact "
              f"{row['validation_exact_rules']}/{len(validation_rules)}", flush=True)
        score = (row["validation_exact_rules"], -row["validation_wrong_neighbourhoods"], -row["train_loss"])
        if best is None or score > best[0]:
            best = (score, epoch, {key: value.clone() for key, value in model.state_dict().items()})
    model.load_state_dict(best[2])
    model.eval()
    return model, best[1], history


@torch.inference_mode()
def long_rollouts(model, family, held_out, generations, seed):
    rng = np.random.default_rng(seed)
    shape = (1, 64) if family == "elementary" else (30, 40)
    world = (rng.random(shape) < 0.35).astype(np.uint8)
    results = []
    for name, bits in held_out.items():
        rule = torch.tensor([bits], dtype=torch.float32)
        simulator, network, worst = world, torch.from_numpy(world).float()[None, None], 0
        for _ in range(generations):
            simulator = reference_next(simulator, bits, family)
            network = (model(network, rule) >= 0).float()
            worst = max(worst, int((network[0, 0].numpy() != simulator).sum()))
        results.append({"rule": name, "generations": generations, "max_mismatched_cells": worst})
    return results


def evaluate_family(model, family, data, args):
    split_rules = {split: {rule_name(family, bits) for bits in item["bits"]} for split, item in data.items()}
    everything = all_rules(family)
    wrong = wrong_neighbourhoods(model, family, everything)
    names = [rule_name(family, bits) for bits in everything]
    seen = split_rules["train"] | split_rules["validation"] | split_rules["test"]

    def group(selected):
        selected = np.asarray(selected)
        return {"rules": int(selected.sum()), "exact_rules": int(((wrong == 0) & selected).sum()),
                "wrong_neighbourhoods": int(wrong[selected].sum())}

    held_out = {}
    for name, bits in zip(data["test"]["names"], data["test"]["bits"]):
        if name in args.held_out:
            held_out[name] = bits.tolist()
    test_frames = data["test"]["frames"]
    famous = []
    for name in args.held_out:
        bits = held_out[name]
        index = [i for i, other in enumerate(data["test"]["names"]) if other == name]
        rule = torch.tensor([bits] * len(index), dtype=torch.float32)
        network = torch.from_numpy(test_frames[index, 0]).float()[:, None]
        mismatched = 0
        with torch.inference_mode():
            for step in range(1, test_frames.shape[1]):
                network = (model(network, rule) >= 0).float()
                mismatched += int((network[:, 0].numpy() != test_frames[index, step]).sum())
        famous.append({"rule": name, "bits": bits_text(family, bits),
                       "wrong_neighbourhoods": int(wrong[names.index(name)]),
                       "simulations": len(index), "steps": test_frames.shape[1] - 1,
                       "mismatched_cells_vs_simulator": mismatched})
    return {
        "test_pairs": pair_metrics(model, data["test"]),
        "all_rules": group(np.ones(len(names), dtype=bool)),
        "train_rules": group([name in split_rules["train"] for name in names]),
        "validation_rules": group([name in split_rules["validation"] for name in names]),
        "test_rules": group([name in split_rules["test"] for name in names]),
        "never_in_dataset": group([name not in seen for name in names]),
        "famous": famous,
        "long_rollouts": long_rollouts(model, family, held_out, args.generations, args.seed),
    }


def write_report(output, results):
    lines = [
        "# O rețea pentru o familie întreagă de reguli",
        "",
        "Rețeaua primește grila și regula ca biți: 18 pentru regulile de tip Game of Life (B/S), "
        "8 pentru regulile elementare pe un rând (codul Wolfram). Etichetele vin din simulatorul "
        "Morphix, câte o regulă pe simulare; împărțirea e pe reguli, iar regulile cunoscute apar "
        "doar în test. Câmpul receptiv este exact vecinătatea regulii, deci verificarea pe toate "
        "vecinătățile, pentru fiecare regulă din familie, arată unde rețeaua e exactă pe orice grilă.",
        "",
    ]
    for family, result in results.items():
        evaluation, summary = result["evaluation"], result["summary"]
        lines += [
            f"## {family}",
            "",
            f"{summary['parameters']:,} parametri, {summary['epochs']} epoci (cea mai bună: {summary['best_epoch']}), "
            f"{summary['train_rules']} reguli în antrenare, {summary['duration_seconds']:.0f} s pe CPU.",
            "",
            "| Reguli | Câte | Exacte pe toate vecinătățile | Vecinătăți greșite |",
            "| --- | ---: | ---: | ---: |",
        ]
        for key, label in (("train_rules", "din antrenare"), ("validation_rules", "din validare"),
                           ("test_rules", "din test (nevăzute)"), ("never_in_dataset", "care nu apar deloc în dataset"),
                           ("all_rules", "toate regulile familiei")):
            group = evaluation[key]
            lines.append(f"| {label} | {group['rules']:,} | {group['exact_rules']:,} | {group['wrong_neighbourhoods']:,} |")
        pairs = evaluation["test_pairs"]
        lines += [
            "",
            f"Pe perechile de test: {pairs['cell_accuracy']:.4%} celule corecte, "
            f"{pairs['exact_grids']:.2%} grile complet corecte.",
            "",
            "| Regulă cunoscută (doar în test) | Biți | Vecinătăți greșite | Celule diferite față de simulator | "
            f"{evaluation['long_rollouts'][0]['generations']} generații, din generația 0 |",
            "| --- | --- | ---: | ---: | ---: |",
        ]
        rollouts = {item["rule"]: item for item in evaluation["long_rollouts"]}
        for item in evaluation["famous"]:
            lines.append(f"| {item['rule']} | `{item['bits']}` | {item['wrong_neighbourhoods']} | "
                         f"{item['mismatched_cells_vs_simulator']} ({item['simulations']} simulări × {item['steps']} pași) | "
                         f"{rollouts[item['rule']]['max_mismatched_cells']} |")
        lines.append("")
    (output / "report.md").write_text("\n".join(lines), encoding="utf-8")


def run(args):
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=args.overwrite)
    torch.set_num_threads(args.threads)
    results = {}
    for family in args.families:
        started = time.perf_counter()
        path = Path(getattr(args, family.replace("-", "_")))
        metadata, data = load_family(path, family)
        family_args = argparse.Namespace(**{**vars(args), "held_out": metadata["held_out_rules"],
                                            "epochs": args.epochs if family == "life-like" else args.elementary_epochs})
        model, best_epoch, history = train_family(family, data, family_args)
        evaluation = evaluate_family(model, family, data, family_args)
        dataset_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        summary = {
            "dataset": path.name, "dataset_sha256": dataset_hash,
            "parameters": sum(p.numel() for p in model.parameters()),
            "train_rules": len({tuple(bits) for bits in data["train"]["bits"]}),
            "width": args.width, "learning_rate": args.learning_rate, "batch_size": args.batch_size,
            "epochs": family_args.epochs, "best_epoch": best_epoch, "seed": args.seed,
            "versions": {"python": platform.python_version(), "torch": torch.__version__},
            "duration_seconds": time.perf_counter() - started,
        }
        folder = output / family
        folder.mkdir(exist_ok=True)
        torch.save({"state_dict": model.state_dict(), "family": family, "rule_bits": FAMILIES[family]["bits"],
                    "kernel": FAMILIES[family]["kernel"], "width": args.width,
                    "dataset_sha256": dataset_hash}, folder / "model.pt")
        results[family] = {"summary": summary, "history": history, "evaluation": evaluation}
        (folder / "metrics.json").write_text(json.dumps(results[family], indent=2), encoding="utf-8")
        exact = evaluation["all_rules"]
        print(f"{family}: {exact['exact_rules']:,}/{exact['rules']:,} rules exact on every neighbourhood", flush=True)
    write_report(output, results)
    print(f"Report: {output / 'report.md'}")
    return results


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--life-like", default=ROOT / "data" / "life-like.jsonl")
    parser.add_argument("--elementary", default=ROOT / "data" / "elementary.jsonl")
    parser.add_argument("--families", nargs="+", choices=list(FAMILIES), default=list(FAMILIES))
    parser.add_argument("--output", default=ROOT / "results" / "universal")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--elementary-epochs", type=int, default=60)
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=3e-3)
    parser.add_argument("--generations", type=int, default=200)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=8)
    return parser.parse_args(argv)


if __name__ == "__main__":
    run(parse_arguments())
