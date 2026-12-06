"""Inference with the two dedicated L11 models; never calls an agent or API."""

import copy
import json
import math
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = threading.Lock()
MODELS = {}


def canonical(value):
    """Rust serializes scalar probabilities as constant expression objects."""
    if not isinstance(value, dict) or not isinstance(value.get("rules"), list) or not all(isinstance(rule, dict) for rule in value["rules"]):
        raise ValueError("Invalid automaton definition")
    result = copy.deepcopy(value)
    for rule in result.get("rules", []):
        if type(rule.get("probability")) in (int, float):
            rule["probability"] = {"kind": "constant", "args": rule["probability"]}
    return result


def validate_request(payload):
    if not isinstance(payload, dict) or set(payload) != {"automaton", "world", "steps"}:
        raise ValueError("Expected automaton, world and steps only")
    steps = payload["steps"]
    if type(steps) is not int or not 0 <= steps <= 50:
        raise ValueError("NN comparison supports 0..50 steps")
    name = None
    for candidate in ("game-of-life", "diffusion"):
        definition = json.loads((ROOT / f"backend/examples/{candidate}.json").read_text(encoding="utf-8"))["automaton"]
        if canonical(payload["automaton"]) == canonical(definition):
            name = candidate
            break
    if name is None:
        raise ValueError("NN models support only the unchanged Game of Life and diffusion definitions")
    world = payload["world"]
    if not isinstance(world, dict) or set(world) != {"cells", "agents"} or world["agents"] != []:
        raise ValueError("NN comparison requires a cell grid without agents")
    cells = world["cells"]
    if not isinstance(cells, list) or not cells or not isinstance(cells[0], list) or not cells[0]:
        raise ValueError("Grid must be non-empty")
    width = len(cells[0])
    if len(cells) * width * max(1, steps) > 200000:
        raise ValueError("NN comparison exceeds 200000 cell steps")
    grid = []
    for row in cells:
        if not isinstance(row, list) or len(row) != width:
            raise ValueError("Grid must be rectangular")
        values = []
        for state in row:
            if not isinstance(state, dict) or set(state) != {"type_id", "properties"} or type(state["type_id"]) is not int:
                raise ValueError("Invalid cell state")
            if name == "game-of-life":
                if state["type_id"] not in (0, 1) or state["properties"] != {}:
                    raise ValueError("Game of Life requires type 0 or 1 and no properties")
                values.append(state["type_id"])
            else:
                props = state["properties"]
                if state["type_id"] != 0 or not isinstance(props, dict) or set(props) != {"temperature"}:
                    raise ValueError("Diffusion requires type 0 with temperature")
                value = props["temperature"]
                if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 100:
                    raise ValueError("Temperature must be finite and in 0..100")
                values.append(value / 100)
        grid.append(values)
    return name, grid, steps


def load_model(name, torch):
    if name not in MODELS:
        nn = torch.nn
        # Same layer names and architectures as experiments/train.py and diffusion.py.
        class Model(nn.Module):
            def __init__(self):
                super().__init__()
                if name == "game-of-life":
                    self.layers = nn.Sequential(nn.Conv2d(1, 32, 3, padding=1), nn.ReLU(),
                                                nn.Conv2d(32, 32, 1), nn.ReLU(), nn.Conv2d(32, 1, 1))
                else:
                    self.convolution = nn.Conv2d(1, 1, 3, padding=1, padding_mode="circular", bias=False)

            def forward(self, inputs):
                return self.layers(inputs) if name == "game-of-life" else self.convolution(inputs)

        checkpoint = torch.load(ROOT / f"experiments/results/{name}/model.pt", map_location="cpu", weights_only=True)
        model = Model()
        model.load_state_dict(checkpoint["state_dict"])
        model.eval()
        MODELS[name] = model
    return MODELS[name]


def predict(payload):
    name, grid, steps = validate_request(payload)
    import torch  # Parser and health endpoint also work without PyTorch installed.
    with LOCK:
        torch.set_num_threads(4)
        model = load_model(name, torch)
        value = torch.tensor(grid, dtype=torch.float32)[None, None]
        with torch.inference_mode():
            for _ in range(steps):
                value = model(value)
                if name == "game-of-life":
                    value = (value >= 0).float()
        if not torch.isfinite(value).all():
            raise RuntimeError("Model produced non-finite values")
        values = value[0, 0].tolist()
    cells = [[{"type_id": int(v) if name == "game-of-life" else 0,
               "properties": {} if name == "game-of-life" else {"temperature": v * 100}}
              for v in row] for row in values]
    return {"model": f"L11 {name}", "world": {"cells": cells, "agents": []}}
