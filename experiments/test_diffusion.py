import argparse
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from diffusion import DiffusionModel, float_rollout, regression_metrics, train_diffusion
from train import load_dataset


def write_diffusion_fixture(path):
    metadata = {
        "kind": "metadata", "format_version": 1, "task": "next_generation_regression",
        "automaton": {"name": "Heat diffusion", "boundary": {"kind": "wrap"}},
        "property": "temperature", "value_range": [0, 100],
        "rows": 5, "columns": 6, "steps": 3, "simulations": 10, "pairs": 30,
        "base_seed": 30000, "split_counts": {"train": 7, "validation": 1, "test": 2},
    }
    records = [metadata]
    for simulation_id in range(10):
        random = np.random.default_rng(30000 + simulation_id)
        grid = random.uniform(0, 100, size=(5, 6))
        frames = [grid.tolist()]
        for _ in range(3):
            grid = (grid + np.roll(grid, 1, 0) + np.roll(grid, -1, 0)
                    + np.roll(grid, 1, 1) + np.roll(grid, -1, 1)) / 5
            frames.append(grid.tolist())
        records.append({"kind": "simulation", "simulation_id": simulation_id,
                        "seed": 30000 + simulation_id,
                        "split": "train" if simulation_id < 7 else "validation" if simulation_id == 7 else "test",
                        "generations": frames})
    path.write_text("\n".join(json.dumps(record) for record in records), encoding="utf-8")
    return records


class DiffusionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "diffusion.jsonl"
        self.records = write_diffusion_fixture(self.path)

    def test_numeric_loader_normalizes_and_preserves_simulation_splits(self):
        _, datasets, origins = load_dataset(self.path, regression=True)
        inputs, targets = datasets["test"].tensors
        self.assertEqual(len(inputs), 6)
        self.assertEqual({origin["seed"] for origin in origins["test"]}, {30008, 30009})
        np.testing.assert_allclose(inputs[0, 0].numpy() * 100,
                                   self.records[9]["generations"][0], atol=1e-5)
        np.testing.assert_allclose(targets[0, 0].numpy() * 100,
                                   self.records[9]["generations"][1], atol=1e-5)
        self.assertTrue(((inputs >= 0) & (inputs <= 1)).all())
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            load_dataset(self.path)

    def test_invalid_temperatures_are_rejected(self):
        for value in (float("nan"), float("inf"), -1, 101, "40"):
            with self.subTest(value=value):
                self.records = write_diffusion_fixture(self.path)
                self.records[1]["generations"][0][0][0] = value
                self.path.write_text("\n".join(json.dumps(record) for record in self.records), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "temperature"):
                    load_dataset(self.path, regression=True)

    def test_metrics_use_degrees_celsius(self):
        result = regression_metrics(torch.tensor([0.0, 1.0]), torch.tensor([0.5, 0.5]))
        self.assertEqual(result["mae_c"], 50)
        self.assertEqual(result["rmse_c"], 50)
        self.assertEqual(result["mse_c2"], 2500)
        self.assertEqual(result["max_error_c"], 50)
        self.assertEqual(result["out_of_range_cells"], 0)

    def test_float_rollout_keeps_fractional_values_and_does_not_clip(self):
        class IncrementModel(torch.nn.Module):
            def forward(self, inputs):
                return inputs + 0.125

        states = float_rollout(IncrementModel(), torch.zeros(1, 1, 5, 6), 10)
        self.assertTrue((states[0] == 0.125).all())
        self.assertTrue((states[1] == 0.25).all())
        self.assertTrue((states[-1] == 1.25).all())
        metrics = regression_metrics(states[-1], torch.ones_like(states[-1]))
        self.assertEqual(metrics["out_of_range_cells"], 30)

    def test_convolution_can_represent_wrapped_diffusion(self):
        model = DiffusionModel()
        with torch.no_grad():
            model.convolution.weight.zero_()
            for row, column in ((0, 1), (1, 0), (1, 1), (1, 2), (2, 1)):
                model.convolution.weight[0, 0, row, column] = 0.2
        grid = np.zeros((5, 6), dtype=np.float32)
        grid[0, 0] = 1
        expected = (grid + np.roll(grid, 1, 0) + np.roll(grid, -1, 0)
                    + np.roll(grid, 1, 1) + np.roll(grid, -1, 1)) / 5
        prediction = model(torch.from_numpy(grid)[None, None]).detach()[0, 0].numpy()
        np.testing.assert_allclose(prediction, expected, atol=1e-7)
        self.assertAlmostEqual(float(prediction[-1, 0]), 0.2)
        self.assertAlmostEqual(float(prediction[0, -1]), 0.2)

    def test_training_saves_a_reloadable_model_metrics_and_heatmaps(self):
        args = argparse.Namespace(dataset=self.path, output=self.root / "result",
                                  epochs=3, steps=3, seed=7, threads=1)
        result = train_diffusion(args)
        self.assertEqual(result["parameters"], 9)
        self.assertEqual(len(result["per_step"]), 3)
        self.assertTrue(np.isfinite(result["rollout"]["final_step"]["nn"]["mae_c"]))
        checkpoint = torch.load(args.output / "model.pt", weights_only=True)
        model = DiffusionModel()
        model.load_state_dict(checkpoint["state_dict"])
        self.assertEqual(checkpoint["task"], "diffusion_regression")
        for name in ("report.md", "model.pt", "history.csv", "steps.csv", "metrics.json",
                     "training-and-rollout.png", "heatmaps.png"):
            self.assertGreater((args.output / name).stat().st_size, 0)
        with self.assertRaisesRegex(ValueError, "already exists"):
            train_diffusion(args)


if __name__ == "__main__":
    unittest.main()
