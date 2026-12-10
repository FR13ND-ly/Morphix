import copy
import json
import unittest
from pathlib import Path

from predictor import ROOT, canonical, predict, rule_input, validate_request


def request(name="game-of-life", steps=2):
    data = json.loads((ROOT / f"backend/examples/{name}.json").read_text(encoding="utf-8"))
    return {"automaton": data["automaton"], "world": data["initial_world"], "steps": steps}


GAME_OF_LIFE = {"family": "life-like", "birth": [3], "survival": [2, 3]}


def life_like_next(grid, birth, survival):
    rows, cols = len(grid), len(grid[0])
    result = []
    for r in range(rows):
        row = []
        for c in range(cols):
            alive = sum(grid[rr][cc] for rr in range(max(0, r - 1), min(rows, r + 2))
                        for cc in range(max(0, c - 1), min(cols, c + 2)) if (rr, cc) != (r, c))
            row.append(int(alive in (survival if grid[r][c] else birth)))
        result.append(row)
    return result


def elementary_next(row, code):
    padded = [0, *row, 0]
    return [(code >> (padded[i] * 4 + padded[i + 1] * 2 + padded[i + 2])) & 1 for i in range(len(row))]


class PredictionTests(unittest.TestCase):
    def test_only_exact_supported_definitions_are_accepted(self):
        payload = request()
        payload["automaton"]["rules"][0]["probability"] = .2
        with self.assertRaises(ValueError): validate_request(payload)

    def test_rust_probability_serialization_is_accepted(self):
        payload = request()
        payload["automaton"] = canonical(payload["automaton"])
        self.assertEqual(validate_request(payload)[0], "game-of-life")

    def test_definition_and_type_names_are_ignored(self):
        payload = request()
        payload["automaton"]["name"] = "Joc"
        payload["automaton"]["object_types"][0]["name"] = "mort"
        payload["automaton"]["object_types"][1]["name"] = "viu"
        self.assertEqual(validate_request(payload)[0], "game-of-life")

    def test_rules_become_bits(self):
        self.assertEqual(rule_input(GAME_OF_LIFE), ("life-like", [0, 0, 0, 1, 0, 0, 0, 0, 0,
                                                                  0, 0, 1, 1, 0, 0, 0, 0, 0]))
        self.assertEqual(rule_input({"family": "elementary", "code": 30}),
                         ("elementary", [0, 1, 1, 1, 1, 0, 0, 0]))
        for rule in [None, {"family": "diffusion"}, {"family": "elementary", "code": 256},
                     {"family": "elementary", "code": True}, {"family": "life-like", "birth": [9], "survival": []},
                     {"family": "life-like", "birth": [3]}, {**GAME_OF_LIFE, "extra": 1}]:
            with self.subTest(rule=rule), self.assertRaises(ValueError): rule_input(rule)

    def test_rejects_bad_shapes_steps_states_and_agents(self):
        for key, value in [("steps", 51), ("steps", True), ("steps", -1), ("automaton", None),
                           ("automaton", {"rules":[0]}),
                           ("world", {"cells": [], "agents": []}),
                           ("world", {"cells": [[{"type_id": 9, "properties": {}}]], "agents": []})]:
            payload = request(); payload[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError): validate_request(payload)
        with self.assertRaises(ValueError): validate_request({})

    def test_continuous_values_are_normalized(self):
        payload = request("diffusion")
        name, grid, steps = validate_request(payload)
        self.assertEqual(name, "diffusion")
        self.assertEqual(grid[0][0], payload["world"]["cells"][0][0]["properties"]["temperature"] / 100)
        payload["world"]["cells"][0][0]["properties"]["temperature"] = float("nan")
        with self.assertRaises(ValueError): validate_request(payload)

    def test_saved_models_predict_actual_transitions(self):
        try:
            import torch
        except ImportError:
            self.skipTest("Install experiments/requirements.txt to test NN inference")
        for name in ("game-of-life", "diffusion"):
            payload = request(name, 1)
            if not (ROOT / f"experiments/results/{name}/model.pt").exists():
                self.skipTest("Train/package the L11 models first")
            original = copy.deepcopy(payload)
            output = predict(payload)
            self.assertEqual(payload, original)
            cells = payload["world"]["cells"]
            rows, cols = len(cells), len(cells[0])
            for r in range(rows):
                for c in range(cols):
                    actual = output["world"]["cells"][r][c]
                    if name == "game-of-life":
                        alive = sum(cells[rr][cc]["type_id"] for rr in range(max(0, r-1), min(rows, r+2))
                                    for cc in range(max(0, c-1), min(cols, c+2)) if (rr, cc) != (r, c))
                        expected = int(alive == 3 or (cells[r][c]["type_id"] == 1 and alive == 2))
                        self.assertEqual(actual["type_id"], expected)
                    else:
                        expected = sum(cells[rr % rows][cc % cols]["properties"]["temperature"]
                                       for rr, cc in [(r,c),(r-1,c),(r+1,c),(r,c-1),(r,c+1)]) / 5
                        self.assertAlmostEqual(actual["properties"]["temperature"], expected, delta=.0001)


if __name__ == "__main__":
    unittest.main()
