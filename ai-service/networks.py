import json
import math
import os
import re
import shutil
import threading
import time
import uuid
from datetime import date
from pathlib import Path

import table_network
import value_network
from predictor import LOCK, MODELS, ROOT, UNIVERSAL, load_model, load_universal, rule_input

PRETRAINED = ROOT / "experiments/results/networks"
TRAINED = Path(os.environ.get("MORPHIX_TRAINED_DIR", ROOT / "ai-service/trained"))

ROLLOUT_MAX_STEPS = 1000
ROLLOUT_MAX_CELL_STEPS = 1_000_000
TRAIN_MAX_BYTES = 16 * 1024 * 1024
TRAIN_SECONDS = 150

BUILTIN = [
    {
        "id": "life-like", "name": "Universală B/S", "kind": "life-like", "tag": "universală",
        "rules": "2 tipuri, Moore; regula intră ca 18 biți",
        "comparison": "celulă cu celulă",
        "verified": "toate cele 262.144 de reguli × 512 vecinătăți",
        "examples": ["Game of Life", "HighLife", "Model de vot"],
        "model": "experiments/results/universal/life-like/model.pt",
        "metrics": "experiments/results/universal/life-like/metrics.json",
        "train": "python experiments/universal.py --family life-like",
    },
    {
        "id": "elementary", "name": "Universală elementară", "kind": "elementary", "tag": "universală",
        "rules": "2 tipuri, vecinii din stânga și din dreapta; regula intră ca 8 biți",
        "comparison": "celulă cu celulă",
        "verified": "toate cele 256 de reguli × 8 vecinătăți",
        "examples": ["Rule 30", "Rule 110"],
        "model": "experiments/results/universal/elementary/model.pt",
        "metrics": "experiments/results/universal/elementary/metrics.json",
        "train": "python experiments/universal.py --family elementary",
    },
    {
        "id": "game-of-life", "name": "Doar Game of Life", "kind": "game-of-life", "tag": "prima rețea L11",
        "rules": "doar B3/S23",
        "comparison": "celulă cu celulă",
        "verified": "512 vecinătăți",
        "examples": ["Game of Life, ca alternativă"],
        "model": "experiments/results/game-of-life/model.pt",
        "metrics": "experiments/results/game-of-life/metrics.json",
        "train": "python experiments/train.py",
    },
    {
        "id": "diffusion", "name": "Regresie difuzie", "kind": "diffusion", "tag": "L11",
        "rules": "o proprietate reală, von Neumann; media celulei cu cei 4 vecini",
        "comparison": "eroarea medie, în unitățile proprietății",
        "verified": "simulările de test (50 de pași)",
        "examples": ["Difuzie"],
        "model": "experiments/results/diffusion/model.pt",
        "metrics": "experiments/results/diffusion/metrics.json",
        "train": "python experiments/diffusion.py",
        "order": 30,
    },
]

JOBS = {}
JOBS_LOCK = threading.Lock()


def builtin_entry(spec):
    entry = {key: value for key, value in spec.items() if key not in ("model", "metrics", "train")}
    entry["origin"] = "pretrained"
    entry["missing"] = not (ROOT / spec["model"]).exists()
    if entry["missing"]:
        entry["reason"] = f"Modelul nu este salvat; rulează {spec['train']}."
    try:
        metrics = json.loads((ROOT / spec["metrics"]).read_text(encoding="utf-8"))
        entry["parameters"] = metrics.get("summary", metrics)["parameters"]
    except (OSError, ValueError, KeyError):
        entry["parameters"] = None
    return entry


def saved_entries(folder, origin):
    entries = []
    if not folder.is_dir():
        return entries
    for path in sorted(folder.glob("*/network.json")):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if entry.get("id") != path.parent.name:
            continue
        entry["origin"] = origin
        entry["missing"] = not (path.parent / "model.pt").exists()
        entries.append(entry)
    return sorted(entries, key=lambda e: (e.get("order", 100), e.get("trained_at", ""), e["id"]))


def catalog():
    builtin = [builtin_entry(spec) for spec in BUILTIN]
    pretrained = sorted([e for e in builtin if "order" not in e] + saved_entries(PRETRAINED, "pretrained")
                        + [e for e in builtin if "order" in e], key=lambda e: e.get("order", 0))
    return pretrained + saved_entries(TRAINED, "user")


def find(network_id):
    for entry in catalog():
        if entry["id"] == network_id:
            return entry
    raise LookupError("Rețeaua nu există în catalog.")


def folder_of(entry):
    return (PRETRAINED if entry["origin"] == "pretrained" else TRAINED) / entry["id"]


def check_rollout(payload):
    keys = {"network", "grid", "border", "steps", "from", "seed", "rule"}
    if not isinstance(payload, dict) or not {"network", "grid", "steps"} <= set(payload) <= keys:
        raise ValueError("Expected network, grid, border, steps, from, seed and rule")
    steps, start, seed = payload["steps"], payload.get("from", 0), payload.get("seed", 0)
    if type(steps) is not int or not 0 <= steps <= ROLLOUT_MAX_STEPS:
        raise ValueError(f"steps must be in 0..{ROLLOUT_MAX_STEPS}")
    if type(start) is not int or not 0 <= start <= steps:
        raise ValueError("from must be in 0..steps")
    if type(seed) is not int or not 0 <= seed < 2 ** 63:
        raise ValueError("seed must be a non-negative integer")
    grid = payload["grid"]
    if isinstance(grid, list) and grid and isinstance(grid[0], list):
        if len(grid) * len(grid[0]) * max(steps, 1) > ROLLOUT_MAX_CELL_STEPS:
            raise ValueError(f"The rollout exceeds {ROLLOUT_MAX_CELL_STEPS} cell steps")
    return steps, start, seed


def padded(value, kernel, border, functional):
    rows, cols = kernel[0] // 2, kernel[1] // 2
    if border is None:
        return functional.pad(value, (cols, cols, rows, rows), mode="circular")
    return functional.pad(value, (cols, cols, rows, rows), value=float(border))


def binary_rollout(entry, payload, steps, torch):
    functional = torch.nn.functional
    grid = table_network.check_grid(payload["grid"], 2)
    border = payload.get("border")
    if border not in (None, 0):
        raise ValueError("border must be 0 (dead) or null (the world wraps around)")
    value = torch.tensor(grid, dtype=torch.float32)[None, None]
    generations = [grid]
    if entry["kind"] == "game-of-life":
        model = load_model("game-of-life", torch)
        first, rest = model.layers[0], model.layers[1:]

        def step(value):
            return rest(functional.conv2d(padded(value, (3, 3), border, functional), first.weight, first.bias))
    else:
        family, bits = rule_input(payload.get("rule"))
        if family != entry["kind"]:
            raise ValueError("The rule is not from this network's family")
        model = load_universal(family, torch)
        rule = torch.tensor([bits], dtype=torch.float32)
        kernel = UNIVERSAL[family]["kernel"]

        def step(value):
            local = functional.conv2d(padded(value, kernel, border, functional), model.local.weight, model.local.bias)
            hidden = functional.relu(local + model.rule1(rule)[:, :, None, None])
            hidden = functional.relu(model.mix(hidden) + model.rule2(rule)[:, :, None, None])
            return model.out(hidden)
    with torch.inference_mode():
        for _ in range(steps):
            value = (step(value) >= 0).float()
            generations.append(value[0, 0].int().tolist())
    return generations


def rollout(payload):
    steps, start, seed = check_rollout(payload)
    entry = find(payload["network"])
    if entry["missing"]:
        raise LookupError(entry.get("reason", "Modelul nu este salvat."))
    import torch
    with LOCK:
        torch.set_num_threads(4)
        if entry["kind"] in ("life-like", "elementary", "game-of-life"):
            generations = binary_rollout(entry, payload, steps, torch)
        elif entry["kind"] in ("sandpile", "diffusion"):
            generations = values_rollout(entry, payload, steps, torch)
        elif entry["kind"] == "table":
            types = len(entry["types"])
            grid = table_network.check_grid(payload["grid"], types)
            border = table_network.check_border(payload.get("border"), types)
            key = f"table/{entry['origin']}/{entry['id']}"
            if key not in MODELS:
                MODELS[key] = table_network.load(folder_of(entry) / "model.pt", torch)
            generations = table_network.rollout(MODELS[key], grid, border, steps, seed,
                                                entry["deterministic"], torch)
        else:
            raise ValueError("This network does not run on a grid of types")
    return {"model": entry["name"], "generations": generations[start:]}


def check_values(grid):
    if (not isinstance(grid, list) or not grid or not all(isinstance(row, list) and row for row in grid)
            or len({len(row) for row in grid}) != 1
            or any(type(v) not in (int, float) or not math.isfinite(v) for row in grid for v in row)):
        raise ValueError("grid must be a non-empty rectangle of finite numbers")
    return grid


def values_rollout(entry, payload, steps, torch):
    grid = check_values(payload["grid"])
    border = payload.get("border")
    if border is not None and (type(border) not in (int, float) or not math.isfinite(border)):
        raise ValueError("border must be a number or null (the world wraps around)")
    if entry["kind"] == "sandpile":
        key = f"sandpile/{entry['origin']}/{entry['id']}"
        if key not in MODELS:
            MODELS[key] = value_network.load(folder_of(entry) / "model.pt", torch)
        return value_network.rollout(MODELS[key], grid, border, steps, torch)
    functional = torch.nn.functional
    convolution = load_model("diffusion", torch).convolution
    value = torch.tensor(grid, dtype=torch.float32)[None, None] / 100
    generations = [grid]
    with torch.inference_mode():
        for _ in range(steps):
            edge = None if border is None else border / 100
            value = functional.conv2d(padded(value, (3, 3), edge, functional), convolution.weight)
            generations.append((value[0, 0] * 100).tolist())
    return generations


def slug(name):
    plain = name.lower().translate(str.maketrans("ăâîșşțţ", "aaisstt"))
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40] or "retea"


def check_training(payload):
    keys = {"name", "description", "types", "border", "fingerprint", "table", "frames"}
    if not isinstance(payload, dict) or set(payload) != keys:
        raise ValueError("Expected " + ", ".join(sorted(keys)))
    name, fingerprint, names = payload["name"], payload["fingerprint"], payload["types"]
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise ValueError("name must have 1..80 characters")
    if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{32}", fingerprint):
        raise ValueError("fingerprint must be 32 hex digits")
    types, _, _ = table_network.check_table(payload["table"])
    if not isinstance(names, list) or len(names) != types or not all(isinstance(n, str) for n in names):
        raise ValueError("types must name every type of the table")
    table_network.check_border(payload["border"], types)
    frames = payload["frames"]
    if not isinstance(frames, list) or not 1 <= len(frames) <= 2000:
        raise ValueError("frames must hold 1..2000 simulations")
    for simulation in frames:
        if not isinstance(simulation, list) or not 2 <= len(simulation) <= 100:
            raise ValueError("Each simulation must have 2..100 generations")
        for grid in simulation:
            table_network.check_grid(grid, types, "frames")


def public(job):
    return {key: value for key, value in job.items() if not key.startswith("_")}


def start_training(payload):
    check_training(payload)
    with JOBS_LOCK:
        if any(job["status"] == "running" for job in JOBS.values()):
            raise FileExistsError("O rețea se antrenează deja; așteaptă să se termine.")
        job_id = uuid.uuid4().hex[:12]
        job = JOBS[job_id] = {"id": job_id, "status": "running", "phase": "data", "name": payload["name"].strip(),
                              "neighborhoods": len(payload["table"]["next"]), "simulations": len(payload["frames"]),
                              "started": time.time(),
                              "_cancel": threading.Event()}
    threading.Thread(target=run_training, args=(job, payload), daemon=True).start()
    return public(job)


def run_training(job, payload):
    try:
        import torch
        torch.set_num_threads(4)

        def progress(update):
            job.update({key: value for key, value in update.items() if key != "loss"})

        model, report = table_network.train(payload["table"], payload["frames"], payload["border"],
                                            seconds=TRAIN_SECONDS, progress=progress,
                                            cancelled=job["_cancel"].is_set)
        base = f"{slug(job['name'])}-{payload['fingerprint'][:6]}"
        network_id = next(name for name in (base if n == 1 else f"{base}-{n}" for n in range(1, 1000))
                          if not (TRAINED / name).exists())
        folder = TRAINED / network_id
        folder.mkdir(parents=True)
        table_network.save(model, folder / "model.pt", torch)
        entry = table_network.entry(network_id, job["name"], payload["types"], payload["border"],
                                    payload["table"], payload["fingerprint"], report)
        entry["trained_at"] = date.today().isoformat()
        entry["description"] = payload["description"]
        (folder / "network.json").write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
        job.update({"status": "done", "phase": "done", "network": network_id,
                    "correct": report["correct"], "exact": report["exact"], "seconds": report["seconds"]})
    except InterruptedError as error:
        job.update({"status": "cancelled", "error": str(error)})
    except Exception as error:
        job.update({"status": "failed", "error": f"Antrenarea a eșuat: {error}"})


def training_job(job_id):
    job = JOBS.get(job_id)
    if job is None:
        raise LookupError("Antrenarea nu există.")
    return public(job)


def cancel_training(job_id):
    job = JOBS.get(job_id)
    if job is None:
        raise LookupError("Antrenarea nu există.")
    job["_cancel"].set()
    return public(job)


def delete(network_id):
    entry = find(network_id)
    if entry["origin"] != "user":
        raise ValueError("Rețelele pre-antrenate nu se pot șterge din aplicație.")
    folder = (TRAINED / entry["id"]).resolve()
    if folder.parent != TRAINED.resolve():
        raise LookupError("Rețeaua nu există în catalog.")
    with LOCK:
        MODELS.pop(f"table/user/{entry['id']}", None)
        shutil.rmtree(folder)
    return {"deleted": entry["id"]}
