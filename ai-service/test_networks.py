import random
import shutil
import tempfile
import time
import unittest
from pathlib import Path

import networks
import table_network
import value_network
from test_predictor import GAME_OF_LIFE, elementary_next, life_like_next

try:
    import torch
except ImportError:
    torch = None

VON_NEUMANN = [[0, 0], [-1, 0], [0, -1], [0, 1], [1, 0]]


def crystal_table():
    nexts = []
    for index in range(2 ** len(VON_NEUMANN)):
        digits = [(index >> bit) & 1 for bit in range(len(VON_NEUMANN))]
        nexts.append(1 if digits[0] == 1 or sum(digits[1:]) == 1 else 0)
    return {"types": 2, "positions": VON_NEUMANN, "next": nexts, "probability": [1] * len(nexts)}


def crystal_next(grid):
    rows, cols = len(grid), len(grid[0])

    def at(r, c):
        return grid[r][c] if 0 <= r < rows and 0 <= c < cols else 0

    return [[1 if grid[r][c] or at(r - 1, c) + at(r, c - 1) + at(r, c + 1) + at(r + 1, c) == 1 else 0
             for c in range(cols)] for r in range(rows)]


def crystal_frames(simulations=60, steps=4, size=8, seed=1):
    rng = random.Random(seed)
    frames = []
    for _ in range(simulations):
        density = rng.random() * 0.6
        grid = [[int(rng.random() < density) for _ in range(size)] for _ in range(size)]
        simulation = [grid]
        for _ in range(steps):
            simulation.append(crystal_next(simulation[-1]))
        frames.append(simulation)
    return frames


def rollout_payload(network, grid, steps=2, **fields):
    return {"network": network, "grid": grid, "steps": steps, **fields}


GLIDER = [[0, 0, 0, 0, 0], [0, 0, 1, 0, 0], [0, 1, 1, 1, 0], [0, 0, 1, 1, 0], [0, 0, 0, 0, 0]]


class CatalogTests(unittest.TestCase):
    def test_lists_universal_first_then_dedicated_then_the_users(self):
        entries = networks.catalog()
        ids = [entry["id"] for entry in entries]
        self.assertEqual(ids[:3], ["life-like", "elementary", "game-of-life"])
        self.assertIn("diffusion", ids)
        origins = [entry["origin"] for entry in entries]
        self.assertEqual(origins, sorted(origins, key=lambda origin: origin == "user"))
        with self.assertRaises(LookupError):
            networks.find("no-such-network")

    def test_rollout_has_its_own_limits(self):
        for steps, start in [(1001, 0), (2, 3), (2, -1), (2, True)]:
            payload = rollout_payload("life-like", GLIDER, steps, rule=GAME_OF_LIFE)
            payload["from"] = start
            with self.subTest(steps=steps, start=start), self.assertRaises(ValueError):
                networks.rollout(payload)
        with self.assertRaises(ValueError):
            networks.rollout(rollout_payload("life-like", [[0] * 40] * 30, 1000, rule=GAME_OF_LIFE))
        with self.assertRaises(ValueError):
            networks.rollout({"network": "life-like", "grid": GLIDER, "steps": 1, "automaton": {}})
        with self.assertRaises(ValueError):
            networks.check_values([[1, float("nan")]])
        with self.assertRaises(ValueError):
            networks.check_values([[1, 2], [3]])


@unittest.skipIf(torch is None, "Install experiments/requirements.txt to test NN inference")
class RolloutTests(unittest.TestCase):
    def require(self, network_id):
        entry = networks.find(network_id)
        if entry["missing"]:
            self.skipTest(f"Train {network_id} first (experiments/)")
        return entry

    def test_universal_networks_follow_rules_they_get_as_bits(self):
        self.require("life-like")
        for birth, survival in [([3], [2, 3]), ([3, 6], [2, 3]), ([2], [])]:
            rule = {"family": "life-like", "birth": birth, "survival": survival}
            payload = rollout_payload("life-like", GLIDER, 5, rule=rule, border=0)
            frames = networks.rollout(payload)["generations"]
            self.assertEqual(frames[0], GLIDER)
            for before, after in zip(frames, frames[1:]):
                self.assertEqual(after, life_like_next(before, birth, survival))
            later = networks.rollout({**payload, "from": 4})
            self.assertEqual(later["generations"], frames[4:])
        with self.assertRaises(ValueError):
            networks.rollout(rollout_payload("life-like", GLIDER, rule={"family": "elementary", "code": 30}, border=0))
        self.require("elementary")
        row = [[0] * 15 + [1] + [0] * 15]
        rule = {"family": "elementary", "code": 30}
        frames = networks.rollout(rollout_payload("elementary", row, 12, rule=rule, border=0))["generations"]
        for before, after in zip(frames, frames[1:]):
            self.assertEqual(after[0], elementary_next(before[0], 30))

    def test_a_dedicated_network_follows_its_table(self):
        entry = self.require("crystal")
        grid = [[0] * 9 for _ in range(9)]
        grid[4][4] = 1
        frames = networks.rollout(rollout_payload("crystal", grid, 6, border=entry["border"]))["generations"]
        for before, after in zip(frames, frames[1:]):
            self.assertEqual(after, crystal_next(before))
        with self.assertRaises(ValueError):
            networks.rollout(rollout_payload("crystal", [[0, 2]], 1, border=0))

    def test_networks_on_values_follow_the_sandpile_and_diffusion(self):
        self.require("sandpile")
        grid = [[4, 0, 9], [3, 7, 1]]
        frames = networks.rollout(rollout_payload("sandpile", grid, 3, border=0))["generations"]
        for before, after in zip(frames, frames[1:]):
            values = torch.tensor(before, dtype=torch.float32)
            expected = value_network.sandpile_next(value_network.neighbourhoods(values, 0, torch), torch)
            self.assertEqual(after, expected.tolist())
        self.require("diffusion")
        grid = [[0.0, 100.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 50.0]]
        frames = networks.rollout(rollout_payload("diffusion", grid, 1))["generations"]
        rows, cols = 3, 3
        for r in range(rows):
            for c in range(cols):
                expected = sum(grid[(r + dr) % rows][(c + dc) % cols]
                               for dr, dc in [(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1)]) / 5
                self.assertAlmostEqual(frames[1][r][c], expected, delta=0.01)

    def test_sandpile_rule_and_verification(self):
        grains = torch.tensor([[4.0, 0, 0, 0, 0], [3.0, 4, 4, 4, 4], [0.0, 1, 2, 3, 0]])
        self.assertEqual(value_network.sandpile_next(grains, torch).tolist(), [0.0, 7.0, 0.0])
        entry = self.require("sandpile")
        model = value_network.load(networks.folder_of(entry) / "model.pt", torch)
        grid = torch.tensor([[5.0, 0.0], [0.0, 0.0]])
        self.assertEqual(model.step(grid, 0).tolist(), [[1.0, 1.0], [1.0, 0.0]])


@unittest.skipIf(torch is None, "Install experiments/requirements.txt to train networks")
class TrainingTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.saved = networks.TRAINED
        networks.TRAINED = self.folder

    def tearDown(self):
        networks.TRAINED = self.saved
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_learns_a_table_from_frames_alone(self):
        table = crystal_table()
        phases = []
        model, report = table_network.train(table, crystal_frames(), 0, epochs=40, seconds=60,
                                            progress=lambda update: phases.append(update["phase"]))
        self.assertTrue(report["exact"])
        self.assertEqual(report["correct"], 32)
        self.assertEqual((phases[0], phases[-1]), ("data", "verification"))
        self.assertEqual(report["simulations"], 60)
        grid = [[0] * 7 for _ in range(7)]
        grid[3][3] = 1
        frames = table_network.rollout(model, grid, 0, 4, 0, True, torch)
        for before, after in zip(frames, frames[1:]):
            self.assertEqual(after, crystal_next(before))
        with self.assertRaises(InterruptedError):
            table_network.train(table, crystal_frames(), 0, epochs=40, seconds=60, cancelled=lambda: True)

    def test_a_training_job_adds_a_network_that_can_be_deleted(self):
        payload = {"name": "Cristal de test", "description": "2 tipuri · 4 vecini · 32 de vecinătăți",
                   "types": ["gol", "cristal"], "border": 0, "fingerprint": "ab" * 16,
                   "table": crystal_table(), "frames": crystal_frames()}
        for key, value in [("name", " "), ("fingerprint", "xyz"), ("types", ["gol"]), ("border", 2),
                           ("frames", [[[[0]]]])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                networks.check_training({**payload, key: value})
        job = networks.start_training(payload)
        self.assertEqual((job["status"], job["simulations"], job["neighborhoods"]), ("running", 60, 32))
        deadline = time.monotonic() + 120
        while networks.training_job(job["id"])["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.2)
        done = networks.training_job(job["id"])
        self.assertEqual(done["status"], "done", done)
        self.assertEqual(done["network"], "cristal-de-test-ababab")
        entry = networks.find(done["network"])
        self.assertEqual(entry["origin"], "user")
        self.assertIn("toate cele 32 de vecinătăți", entry["verified"])
        grid = [[0, 0, 0], [0, 1, 0], [0, 0, 0]]
        frames = networks.rollout(rollout_payload(done["network"], grid, 1, border=0))["generations"]
        self.assertEqual(frames[1], crystal_next(grid))
        again = networks.start_training(payload)
        while networks.training_job(again["id"])["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertEqual(networks.training_job(again["id"])["network"], "cristal-de-test-ababab-2")
        self.assertEqual(networks.delete("cristal-de-test-ababab-2"), {"deleted": "cristal-de-test-ababab-2"})
        with self.assertRaises(ValueError):
            networks.delete("crystal")
        self.assertEqual(networks.delete(done["network"]), {"deleted": done["network"]})
        with self.assertRaises(LookupError):
            networks.find(done["network"])
        with self.assertRaises(LookupError):
            networks.training_job("missing")


if __name__ == "__main__":
    unittest.main()
