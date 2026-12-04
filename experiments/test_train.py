import argparse
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from train import NextGenerationModel, classification_metrics, grouped_metrics, load_dataset, train
from predict import predict
from evaluate import evaluate_checkpoint, rollout, rollout_metrics, test_trajectories
from run_experiments import aggregate_results, can_reuse


def next_grid(grid):
    padded = np.pad(grid, 1)
    neighbors = np.zeros_like(grid)
    for row in range(3):
        for column in range(3):
            if (row, column) != (1, 1):
                neighbors += padded[row:row + grid.shape[0], column:column + grid.shape[1]]
    return ((neighbors == 3) | ((neighbors == 2) & (grid == 1))).astype(int)


def write_fixture(path, rows=5, columns=6, base_seed=42):
    metadata = {
        "kind": "metadata", "format_version": 1, "task": "next_generation",
        "automaton": {"name": "Game of Life", "boundary": {"kind": "fixed", "state": {"type_id": 0}}},
        "rows": rows, "columns": columns, "steps": 3, "simulations": 10, "pairs": 30,
        "base_seed": base_seed, "densities": [0.3],
        "split_counts": {"train": 7, "validation": 1, "test": 2},
    }
    records = [metadata]
    for simulation_id in range(10):
        generator = np.random.default_rng(base_seed + simulation_id)
        grid = (generator.random((rows, columns)) < 0.3).astype(int)
        frames = [grid.tolist()]
        for _ in range(3):
            grid = next_grid(grid)
            frames.append(grid.tolist())
        records.append({
            "kind": "simulation", "simulation_id": simulation_id, "seed": base_seed + simulation_id,
            "split": "train" if simulation_id < 7 else "validation" if simulation_id == 7 else "test",
            "initial_density": 0.3, "generations": frames,
        })
    path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    return records


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "dataset.jsonl"
        self.records = write_fixture(self.path)

    def rewrite(self):
        self.path.write_text("\n".join(json.dumps(record) for record in self.records), encoding="utf-8")

    def test_pairs_preserve_trajectory_boundaries_and_split_membership(self):
        metadata, datasets, origins = load_dataset(self.path)
        self.assertEqual(metadata["pairs"], 30)
        self.assertEqual([len(datasets[split]) for split in ("train", "validation", "test")], [21, 3, 6])
        memberships = [{origin["simulation_id"] for origin in origins[split]} for split in origins]
        self.assertFalse(memberships[0] & memberships[1])
        self.assertFalse(memberships[0] & memberships[2])
        self.assertFalse(memberships[1] & memberships[2])
        inputs, targets = datasets["train"].tensors
        for index in range(len(inputs)):
            expected = next_grid(inputs[index, 0].numpy().astype(int))
            np.testing.assert_array_equal(targets[index, 0].numpy(), expected)

    def test_repeated_seed_in_another_split_is_rejected(self):
        self.records[-1]["seed"] = self.records[1]["seed"]
        self.rewrite()
        with self.assertRaisesRegex(ValueError, "repeated"):
            load_dataset(self.path)

    def test_incomplete_dataset_is_rejected(self):
        self.records.pop()
        self.rewrite()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            load_dataset(self.path)

    def test_invalid_binary_values_or_shapes_are_rejected(self):
        for bad_value in (2, "1", 0.5):
            with self.subTest(value=bad_value):
                self.records = write_fixture(self.path)
                self.records[1]["generations"][0][0][0] = bad_value
                self.rewrite()
                with self.assertRaisesRegex(ValueError, "binary"):
                    load_dataset(self.path)
        self.records = write_fixture(self.path)
        self.records[1]["generations"].pop()
        self.rewrite()
        with self.assertRaisesRegex(ValueError, "binary"):
            load_dataset(self.path)

    def test_training_saves_a_reproducible_reloadable_model_and_report(self):
        results = []
        for run in range(2):
            output = Path(self.directory.name) / f"run-{run}"
            arguments = argparse.Namespace(dataset=self.path, output=output, epochs=2,
                                           batch_size=8, learning_rate=0.003, seed=7, threads=1)
            results.append(train(arguments))
            for name in ("model.pt", "history.csv", "metrics.json", "dataset-summary.json",
                         "training.png", "predictions.png", "report.md"):
                self.assertGreater((output / name).stat().st_size, 0)
            checkpoint = torch.load(output / "model.pt", weights_only=True)
            model = NextGenerationModel()
            model.load_state_dict(checkpoint["state_dict"])
            self.assertEqual(tuple(model(torch.zeros(2, 1, 5, 6)).shape), (2, 1, 5, 6))
            with self.assertRaisesRegex(ValueError, "already exists"):
                train(arguments)
        self.assertEqual(results[0]["test"], results[1]["test"])
        self.assertEqual(results[0]["best_validation_loss"], results[1]["best_validation_loss"])
        self.assertEqual(results[0]["dataset_sha256"], results[1]["dataset_sha256"])


class PredictionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.dataset = root / "dataset.jsonl"
        self.records = write_fixture(self.dataset)
        self.checkpoint = root / "model.pt"
        model = NextGenerationModel()
        # An intentionally wrong model verifies that prediction uses saved weights,
        # rather than returning the expected Rust labels.
        with torch.no_grad():
            for parameter in model.parameters():
                parameter.zero_()
            model.layers[-1].bias.fill_(5)
        torch.save({"metadata": self.records[0], "state_dict": model.state_dict(),
                    "best_epoch": 2}, self.checkpoint)
        self.args = argparse.Namespace(dataset=self.dataset, checkpoint=self.checkpoint,
                                       simulation_id=8, generation=0, output=root / "demo")

    def test_prediction_uses_saved_weights_and_reports_errors_against_labels(self):
        result = predict(self.args)
        self.assertEqual(result["simulation_id"], 8)
        self.assertEqual(result["split"], "test")
        self.assertEqual(result["predicted_generation"], 1)
        prediction = np.asarray(result["prediction"])
        expected = np.asarray(self.records[9]["generations"][1])
        np.testing.assert_array_equal(prediction, np.ones((5, 6)))
        np.testing.assert_array_equal(result["expected"], expected)
        self.assertEqual(result["wrong_cells"], int((expected == 0).sum()))
        self.assertGreater(result["wrong_cells"], 0)
        self.assertAlmostEqual(result["probabilities"][0][0], 0.993307, places=5)
        for name in ("prediction.json", "prediction.png"):
            self.assertGreater((self.args.output / name).stat().st_size, 0)
        checkpoint_before = self.checkpoint.read_bytes()
        predict(self.args)
        self.assertEqual(self.checkpoint.read_bytes(), checkpoint_before)

    def test_training_simulation_and_missing_generation_are_rejected(self):
        for simulation_id, generation in ((0, 0), (999, 0), (8, 3), (8, -1)):
            with self.subTest(simulation_id=simulation_id, generation=generation):
                self.args.simulation_id = simulation_id
                self.args.generation = generation
                with self.assertRaises(ValueError):
                    predict(self.args)
                self.assertFalse(self.args.output.exists())

    def test_different_dataset_metadata_is_rejected(self):
        self.records[0]["base_seed"] = 1000
        self.dataset.write_text("\n".join(json.dumps(record) for record in self.records), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "metadata differs"):
            predict(self.args)
        self.assertFalse(self.args.output.exists())


class MetricTests(unittest.TestCase):
    def test_confusion_counts_and_f1(self):
        target = torch.tensor([[[[1, 1], [0, 0]]]])
        prediction = torch.tensor([[[[1, 0], [1, 0]]]])
        values = classification_metrics(prediction, target)
        self.assertEqual([values[key] for key in ("tp", "fp", "fn", "tn")], [1, 1, 1, 1])
        self.assertEqual(values["f1_alive"], 0.5)
        self.assertEqual(values["accuracy"], 0.5)
        self.assertEqual(values["exact_grid_accuracy"], 0)

    def test_changing_subset_excludes_unchanged_pairs(self):
        inputs = torch.tensor([[[[0, 0]]], [[[0, 0]]]])
        targets = torch.tensor([[[[0, 0]]], [[[0, 1]]]])
        result = grouped_metrics(inputs, inputs, targets)
        self.assertEqual(result["overall"]["grids"], 2)
        self.assertEqual(result["changing"]["grids"], 1)
        self.assertEqual(result["changing"]["accuracy"], 0.5)
        self.assertIsNone(grouped_metrics(inputs, inputs, inputs)["changing"])

    def test_empty_positive_class_has_defined_metrics(self):
        grid = torch.zeros(1, 1, 2, 2)
        values = classification_metrics(grid, grid)
        self.assertEqual(values["accuracy"], 1)
        self.assertEqual(values["exact_grid_accuracy"], 1)
        self.assertEqual(values["f1_alive"], 0)


class RolloutTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.dataset = self.root / "dataset.jsonl"
        self.records = write_fixture(self.dataset)

    def test_autonomous_rollout_feeds_back_its_own_predictions(self):
        class ToggleModel(torch.nn.Module):
            def forward(self, inputs):
                return 0.5 - inputs

        initial = torch.zeros(2, 1, 5, 6)
        predictions = rollout(ToggleModel(), initial, 3)
        self.assertTrue((predictions[0] == 1).all())
        self.assertTrue((predictions[1] == 0).all())
        self.assertTrue((predictions[2] == 1).all())
        expected = torch.zeros_like(predictions)
        identities = [{"simulation_id": 8, "seed": 50}, {"simulation_id": 9, "seed": 51}]
        metrics = rollout_metrics(predictions, expected, identities)
        self.assertAlmostEqual(metrics["overall"]["accuracy"], 1 / 3)
        self.assertEqual([row["accuracy"] for row in metrics["per_step"]], [0, 1, 0])
        self.assertEqual([row["first_error_step"] for row in metrics["per_simulation"]], [1, 1])
        self.assertEqual(metrics["error_free_simulations"], 0)

    def test_trajectories_start_from_generation_zero_and_keep_simulations_separate(self):
        metadata, datasets, origins = load_dataset(self.dataset)
        initial, expected, identities = test_trajectories(metadata, datasets, origins, 3)
        self.assertEqual(tuple(initial.shape), (2, 1, 5, 6))
        self.assertEqual(tuple(expected.shape), (3, 2, 1, 5, 6))
        for index, identity in enumerate(identities):
            frames = self.records[identity["simulation_id"] + 1]["generations"]
            np.testing.assert_array_equal(initial[index, 0], frames[0])
            for step in range(3):
                np.testing.assert_array_equal(expected[step, index, 0], frames[step + 1])
        for invalid_steps in (0, 4):
            with self.assertRaises(ValueError):
                test_trajectories(metadata, datasets, origins, invalid_steps)

    def checkpoint(self):
        model = NextGenerationModel()
        with torch.no_grad():
            for parameter in model.parameters():
                parameter.zero_()
            model.layers[-1].bias.fill_(5)
        path = self.root / "model.pt"
        torch.save({"metadata": self.records[0], "state_dict": model.state_dict(),
                    "settings": {"seed": 7}, "best_epoch": 2}, path)
        return path

    def test_evaluation_accepts_new_dimensions_and_disjoint_seeds(self):
        checkpoint = self.checkpoint()
        new_dataset = self.root / "new-grid.jsonl"
        write_fixture(new_dataset, rows=10, columns=10, base_seed=1000)
        args = argparse.Namespace(checkpoint=checkpoint, dataset=new_dataset,
                                  output=self.root / "evaluation", steps=3, threads=1)
        result = evaluate_checkpoint(args)
        self.assertTrue(result["new_dimensions"])
        self.assertEqual(result["test_simulations"], 2)
        self.assertEqual(result["one_step"]["grids"], 6)
        self.assertEqual(result["rollout"]["overall"]["grids"], 6)
        self.assertEqual(result["rollout"]["error_free_simulations"], 0)
        for name in ("metrics.json", "steps.csv", "rollout.png", "rollout-example.png"):
            self.assertGreater((args.output / name).stat().st_size, 0)

    def test_new_dimension_evaluation_rejects_reused_simulation_seeds(self):
        checkpoint = self.checkpoint()
        new_dataset = self.root / "overlapping-seeds.jsonl"
        write_fixture(new_dataset, rows=10, columns=10)
        args = argparse.Namespace(checkpoint=checkpoint, dataset=new_dataset,
                                  output=self.root / "evaluation", steps=3, threads=1)
        with self.assertRaisesRegex(ValueError, "seeds outside"):
            evaluate_checkpoint(args)
        self.assertFalse(args.output.exists())

    def test_original_test_split_can_be_evaluated_without_retraining(self):
        args = argparse.Namespace(checkpoint=self.checkpoint(), dataset=self.dataset,
                                  output=self.root / "original-evaluation", steps=3, threads=1)
        result = evaluate_checkpoint(args)
        self.assertFalse(result["new_dimensions"])
        self.assertEqual(result["rollout"]["final_step"]["step"], 3)


class ExperimentSeriesTests(unittest.TestCase):
    def test_aggregation_reports_sample_standard_deviation_across_seeds(self):
        runs = []
        for value in (0.7, 0.8, 0.9):
            metrics = {"accuracy": value, "f1_alive": value, "exact_grid_accuracy": value}
            runs.append({"evaluations": {"20x20": {
                "one_step": metrics, "rollout": {"overall": metrics, "final_step": metrics},
            }}})
        result = aggregate_results(runs)["20x20"]
        for mode in result.values():
            self.assertAlmostEqual(mode["accuracy"]["mean"], 0.8)
            self.assertAlmostEqual(mode["accuracy"]["std"], 0.1)

    def test_reuse_requires_the_same_dataset_and_all_training_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = {"epochs": 30, "seed": 42, "learning_rate": 0.003,
                        "batch_size": 64, "threads": 4}
            self.assertFalse(can_reuse(root, "correct-hash", settings))
            (root / "model.pt").write_bytes(b"checkpoint-placeholder")
            (root / "metrics.json").write_text(json.dumps({
                "dataset_sha256": "correct-hash", "settings": settings,
            }), encoding="utf-8")
            self.assertTrue(can_reuse(root, "correct-hash", settings))
            self.assertFalse(can_reuse(root, "another-hash", settings))
            self.assertFalse(can_reuse(root, "correct-hash", {**settings, "seed": 123}))


if __name__ == "__main__":
    unittest.main()
