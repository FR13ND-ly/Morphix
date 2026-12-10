import copy
import math
import time

TOLERANCE = 0.05
WIDTH = 64
BATCH = 32768
WEIGHT_DECAY = 1.0


def check_table(table):
    if not isinstance(table, dict) or set(table) != {"types", "positions", "next", "probability"}:
        raise ValueError("table must have types, positions, next and probability")
    types, positions = table["types"], table["positions"]
    if type(types) is not int or not 2 <= types <= 8:
        raise ValueError("types must be 2..8")
    if (not isinstance(positions, list) or not positions or positions[0] != [0, 0]
            or any(not isinstance(p, list) or len(p) != 2 or any(type(v) is not int or abs(v) > 16 for v in p)
                   for p in positions)
            or len({tuple(p) for p in positions}) != len(positions)):
        raise ValueError("positions must start with [0, 0] and list distinct offsets")
    size = types ** len(positions)
    if size > 300_000:
        raise ValueError("The table is too large")
    nexts, chances = table["next"], table["probability"]
    if (not isinstance(nexts, list) or len(nexts) != size
            or any(type(v) is not int or not 0 <= v < types for v in nexts)):
        raise ValueError("next must give a type for every neighbourhood")
    if (not isinstance(chances, list) or len(chances) != size
            or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in chances)):
        raise ValueError("probability must give a chance 0..1 for every neighbourhood")
    return types, [tuple(p) for p in positions], size


def check_border(border, types):
    if border is not None and (type(border) is not int or not 0 <= border < types):
        raise ValueError("border must be a type index or null (the world wraps around)")
    return border


def check_grid(grid, types, name="grid"):
    if (not isinstance(grid, list) or not grid or not all(isinstance(row, list) and row for row in grid)
            or len({len(row) for row in grid}) != 1
            or any(type(v) is not int or not 0 <= v < types for row in grid for v in row)):
        raise ValueError(f"{name} must be a non-empty rectangle of type indices 0..{types - 1}")
    return grid


def shifted(values, dr, dc, border, fill):
    import torch
    height, width = values.shape[-2:]
    rows, cols = torch.arange(height) + dr, torch.arange(width) + dc
    if border is None:
        return values[..., rows % height, :][..., cols % width]
    out = values[..., rows.clamp(0, height - 1), :][..., cols.clamp(0, width - 1)].clone()
    outside = ((rows < 0) | (rows >= height))[:, None] | ((cols < 0) | (cols >= width))[None, :]
    if outside.any():
        out[..., outside] = fill
    return out


def neighbourhood_indices(grids, types, positions, border):
    index = 0
    for power, (dr, dc) in enumerate(positions):
        index = index + shifted(grids, dr, dc, border, border if border is not None else 0) * types ** power
    return index


def digits(indices, types, positions):
    return [(indices // types ** power) % types for power in range(len(positions))]


def build(types, positions, width=WIDTH):
    import torch
    nn = torch.nn

    class TableNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.types, self.positions = types, positions
            self.neighbourhood = nn.Linear(types * len(positions), width)
            self.mix = nn.Linear(width, width)
            self.out = nn.Linear(width, types)

        def forward(self, features):
            hidden = torch.relu(self.neighbourhood(features))
            return self.out(torch.relu(self.mix(hidden)))

        def features(self, neighbourhoods):
            onehot = nn.functional.one_hot(neighbourhoods.long(), types).float()
            return onehot.flatten(-2)

        def grid_scores(self, grid, border):
            neighbours = torch.stack([shifted(grid, dr, dc, border, border if border is not None else 0)
                                      for dr, dc in positions], dim=-1)
            return self(self.features(neighbours))

    return TableNet()


def parameters(model):
    return sum(p.numel() for p in model.parameters())


def table_targets(table, torch):
    types, positions, size = check_table(table)
    nexts = torch.tensor(table["next"])
    chances = torch.tensor(table["probability"], dtype=torch.float64)
    center = torch.arange(size) % types
    target = torch.zeros(size, types, dtype=torch.float64)
    target[torch.arange(size), center] = 1 - chances
    target[torch.arange(size), nexts] += chances
    return target.float()


def transitions(frames, types, positions, border, torch):
    size = types ** len(positions)
    counts = torch.zeros(size * types, dtype=torch.float64)
    pairs = 0
    for simulation in frames:
        grids = torch.tensor(simulation)
        if grids.ndim != 3 or len(grids) < 2:
            raise ValueError("frames must hold simulations of at least two generations")
        index = neighbourhood_indices(grids[:-1], types, positions, border)
        counts += torch.bincount((index * types + grids[1:]).flatten(), minlength=size * types).double()
        pairs += len(grids) - 1
    return counts.view(size, types), pairs


def evaluate(model, all_features, target, deterministic, torch):
    with torch.inference_mode():
        scores = torch.cat([model(chunk) for chunk in all_features.split(65536)])
        probabilities = torch.softmax(scores, dim=1)
    error = (probabilities - target).abs().max(dim=1).values
    if deterministic:
        correct = (scores.argmax(dim=1) == target.argmax(dim=1))
    else:
        correct = error <= TOLERANCE
    return int(correct.sum()), float(error.max()), float(error.mean())


def train(table, frames, border, epochs=40, seconds=150, seed=0, progress=None, cancelled=None):
    import torch
    types, positions, size = check_table(table)
    check_border(border, types)
    torch.manual_seed(seed)
    started = time.monotonic()
    counts, pairs = transitions(frames, types, positions, border, torch)
    seen = counts.sum(dim=1) > 0
    target = table_targets(table, torch)
    deterministic = all(chance == 1 for chance in table["probability"])
    all_indices = torch.arange(size)
    model = build(types, positions)
    all_features = model.features(torch.stack(digits(all_indices, types, positions), dim=-1))
    train_features = all_features[seen]
    seen_counts = counts[seen].float()
    if deterministic:
        train_target = seen_counts / seen_counts.sum(dim=1, keepdim=True)
        weights = torch.full((len(train_target),), 1 / len(train_target))
    else:
        train_target = seen_counts / seen_counts.sum(dim=1, keepdim=True)
        weights = seen_counts.sum(dim=1) / seen_counts.sum()
    if progress:
        progress({"phase": "data", "pairs": pairs, "transitions": int(counts.sum()),
                  "seen": int(seen.sum()), "neighborhoods": size})
    optimizer = torch.optim.AdamW(model.parameters(), lr=3e-3,
                                  weight_decay=0.0 if deterministic else WEIGHT_DECAY)
    batch = BATCH if len(train_features) > BATCH else None
    steps_per_epoch = 50 if batch is None else max(50, math.ceil(len(train_features) / batch))
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, epochs * steps_per_epoch, eta_min=1e-4)
    history = []
    stop = None
    best = None
    for epoch in range(1, epochs + 1):
        if cancelled and cancelled():
            raise InterruptedError("Antrenarea a fost anulată.")
        model.train()
        for _ in range(steps_per_epoch):
            if batch is None:
                features, wanted, weight = train_features, train_target, weights
            else:
                pick = torch.multinomial(weights, batch, replacement=True)
                features, wanted = train_features[pick], train_target[pick]
                weight = torch.full((batch,), 1 / batch)
            log_probabilities = torch.log_softmax(model(features), dim=1)
            loss = -(weight * (wanted * log_probabilities).sum(dim=1)).sum()
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
            scheduler.step()
        model.eval()
        correct, max_error, mean_error = evaluate(model, all_features, target, deterministic, torch)
        if best is None or (correct, -max_error) > best[0]:
            best = ((correct, -max_error), epoch, copy.deepcopy(model.state_dict()))
        history.append({"epoch": epoch, "loss": round(float(loss.detach()), 6), "correct": correct})
        if progress:
            progress({"phase": "training", "epoch": epoch, "epochs": epochs, "correct": correct,
                      "neighborhoods": size, "loss": float(loss.detach())})
        if correct == size:
            stop = "exact"
            break
        if time.monotonic() - started > seconds:
            stop = "time"
            break
    if progress:
        progress({"phase": "verification", "neighborhoods": size})
    model.load_state_dict(best[2])
    correct, max_error, mean_error = evaluate(model, all_features, target, deterministic, torch)
    report = {
        "neighborhoods": size,
        "correct": correct,
        "exact": correct == size,
        "deterministic": deterministic,
        "tolerance": None if deterministic else TOLERANCE,
        "max_error": round(max_error, 6),
        "mean_error": round(mean_error, 6),
        "seen_in_training": int(seen.sum()),
        "pairs": pairs,
        "simulations": len(frames),
        "transitions": int(counts.sum()),
        "epochs": len(history),
        "best_epoch": best[1],
        "stopped": stop or "epochs",
        "seconds": round(time.monotonic() - started, 1),
        "parameters": parameters(model),
        "history": history,
    }
    return model, report


def save(model, path, torch):
    torch.save({"state_dict": model.state_dict(), "types": model.types,
                "positions": [list(p) for p in model.positions], "width": WIDTH}, path)


def load(path, torch):
    checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    model = build(checkpoint["types"], [tuple(p) for p in checkpoint["positions"]], checkpoint["width"])
    model.load_state_dict(checkpoint["state_dict"])
    model.eval()
    return model


def rollout(model, grid, border, steps, seed, deterministic, torch):
    generator = torch.Generator().manual_seed(seed)
    value = torch.tensor(grid)
    generations = [grid]
    with torch.inference_mode():
        for _ in range(steps):
            scores = model.grid_scores(value, border)
            if deterministic:
                value = scores.argmax(dim=-1)
            else:
                probabilities = torch.softmax(scores, dim=-1)
                draw = torch.rand(probabilities.shape[:-1], generator=generator)[..., None]
                value = (probabilities.cumsum(dim=-1) < draw).sum(dim=-1).clamp(max=model.types - 1)
            generations.append(value.tolist())
    return generations


SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def count_text(count, noun):
    grouped = f"{count:,}".replace(",", ".")
    return f"{grouped} {'' if 1 <= count % 100 <= 19 else 'de '}{noun}"


def neighbourhood_name(positions):
    rest = sorted(tuple(p) for p in positions[1:])
    moore = sorted((dr, dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if (dr, dc) != (0, 0))
    if rest == moore:
        return "Moore"
    if rest == sorted([(-1, 0), (1, 0), (0, -1), (0, 1)]):
        return "von Neumann"
    if rest == [(0, -1), (0, 1)]:
        return "stânga și dreapta"
    return f"{len(rest)} vecini"


def entry(network_id, name, type_names, border, table, fingerprint, report, examples=(), order=None):
    types, positions, size = check_table(table)
    deterministic = report["deterministic"]
    margins = "margini circulare" if border is None else f"margini fixe ({type_names[border]})"
    every = f"toate cele {count_text(size, 'vecinătăți')} ({types}{str(len(positions)).translate(SUPERSCRIPT)})"
    result = {
        "id": network_id,
        "name": name,
        "kind": "table",
        "tag": "dedicată" if deterministic else "dedicată, cu probabilități",
        "rules": f"{types} stări, {neighbourhood_name(positions)}, {margins}"
                 + ("" if deterministic else ", cu probabilități"),
        "comparison": "celulă cu celulă" if deterministic else "proporțiile pe generații",
        "verified": every if deterministic else f"probabilitățile, pe {every}",
        "examples": list(examples),
        "fingerprint": fingerprint,
        "types": list(type_names),
        "border": border,
        "positions": [list(p) for p in positions],
        "deterministic": deterministic,
        "parameters": report["parameters"],
        "verification": {key: report[key] for key in (
            "neighborhoods", "correct", "exact", "tolerance", "max_error", "mean_error", "seen_in_training")},
        "training": {key: report[key] for key in (
            "simulations", "pairs", "transitions", "epochs", "best_epoch", "stopped", "seconds")},
    }
    if order is not None:
        result["order"] = order
    return result
