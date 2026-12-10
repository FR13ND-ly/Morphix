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


def same_definition(left, right):
    left, right = canonical(left), canonical(right)
    for definition in (left, right):
        definition.pop("name", None)
        for object_type in definition.get("object_types") or []:
            if isinstance(object_type, dict):
                object_type.pop("name", None)
    return left == right


def validate_request(payload, max_steps=50, max_cell_steps=200000):
    if not isinstance(payload, dict) or set(payload) != {"automaton", "world", "steps"}:
        raise ValueError("Expected automaton, world and steps only")
    steps = payload["steps"]
    if type(steps) is not int or not 0 <= steps <= max_steps:
        raise ValueError(f"NN comparison supports 0..{max_steps} steps")
    name = None
    for candidate in ("game-of-life", "diffusion"):
        definition = json.loads((ROOT / f"backend/examples/{candidate}.json").read_text(encoding="utf-8"))["automaton"]
        if same_definition(payload["automaton"], definition):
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
    if len(cells) * width * max(1, steps) > max_cell_steps:
        raise ValueError(f"NN comparison exceeds {max_cell_steps} cell steps")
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


UNIVERSAL = {"life-like": {"bits": 18, "kernel": (3, 3)}, "elementary": {"bits": 8, "kernel": (1, 3)}}


def rule_input(rule):
    family = rule.get("family") if isinstance(rule, dict) else None
    if family == "life-like" and set(rule) == {"family", "birth", "survival"}:
        bits = [0] * 18
        for offset, key in ((0, "birth"), (9, "survival")):
            counts = rule[key]
            if not isinstance(counts, list) or any(type(k) is not int or not 0 <= k <= 8 for k in counts):
                raise ValueError(f"{key} must list neighbour counts 0..8")
            for k in counts:
                bits[offset + k] = 1
        return family, bits
    if family == "elementary" and set(rule) == {"family", "code"}:
        code = rule["code"]
        if type(code) is not int or not 0 <= code <= 255:
            raise ValueError("code must be 0..255")
        return family, [(code >> pattern) & 1 for pattern in range(8)]
    raise ValueError("rule must be a life-like (birth, survival) or elementary (code) rule")


def load_universal(family, torch):
    key = f"universal/{family}"
    if key not in MODELS:
        nn, functional = torch.nn, torch.nn.functional

        class RuleNet(nn.Module):
            def __init__(self, bits, kernel, width):
                super().__init__()
                self.local = nn.Conv2d(1, width, kernel, padding=(kernel[0] // 2, kernel[1] // 2))
                self.rule1 = nn.Linear(bits, width, bias=False)
                self.mix = nn.Conv2d(width, width, 1)
                self.rule2 = nn.Linear(bits, width, bias=False)
                self.out = nn.Conv2d(width, 1, 1)

            def forward(self, grids, rules):
                hidden = functional.relu(self.local(grids) + self.rule1(rules)[:, :, None, None])
                hidden = functional.relu(self.mix(hidden) + self.rule2(rules)[:, :, None, None])
                return self.out(hidden)

        checkpoint = torch.load(ROOT / f"experiments/results/universal/{family}/model.pt",
                                map_location="cpu", weights_only=True)
        spec = UNIVERSAL[family]
        if checkpoint["family"] != family or checkpoint["rule_bits"] != spec["bits"]                 or tuple(checkpoint["kernel"]) != spec["kernel"]:
            raise RuntimeError(f"The saved {family} network does not match this service")
        model = RuleNet(spec["bits"], spec["kernel"], checkpoint["width"])
        model.load_state_dict(checkpoint["state_dict"])
        model.eval()
        MODELS[key] = model
    return MODELS[key]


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
