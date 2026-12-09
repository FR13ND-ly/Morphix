import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

import horizon
import questions


def life_step(grid):
    padded = np.pad(grid, 1)
    rows, columns = grid.shape
    neighbors = sum(
        padded[1 + dr : 1 + dr + rows, 1 + dc : 1 + dc + columns]
        for dr in (-1, 0, 1)
        for dc in (-1, 0, 1)
        if (dr, dc) != (0, 0)
    )
    return ((neighbors == 3) | ((grid == 1) & (neighbors == 2))).astype(np.uint8)


def answer(grid, horizon_steps):
    frames = [grid]
    for _ in range(horizon_steps):
        frames.append(life_step(frames[-1]))
    empty = next((i for i, frame in enumerate(frames) if not frame.any()), None)
    cycle = None
    for later in range(len(frames)):
        earlier = next((i for i in range(later) if np.array_equal(frames[i], frames[later])), None)
        if earlier is not None:
            cycle = {"first_generation": earlier, "period": later - earlier}
            break
    regime = (
        "extinct" if empty is not None
        else "unsettled" if cycle is None
        else "still" if cycle["period"] == 1
        else "oscillating"
    )
    final = frames[horizon_steps]
    return regime, [
        {"id": "state_after_n", "question": "", "answer": {"grid": final.tolist()}},
        {"id": "stable_from", "question": "", "answer": {
            "generation": cycle["first_generation"] if cycle and cycle["period"] == 1 else None}},
        {"id": "empty_occurs", "question": "", "answer": {"found_at": empty}},
        {"id": "count_alive", "question": "", "answer": {"count": int(final.sum())}},
        {"id": "cycle", "question": "", "answer": {"cycle": cycle}},
    ]


def write_dataset(path, worlds=40, size=6, horizon_steps=12):
    rng = np.random.default_rng(3)
    splits = ["train"] * (worlds * 70 // 100) + ["validation"] * (worlds * 15 // 100)
    splits += ["test"] * (worlds - len(splits))
    densities = [0.1, 0.2, 0.3, 0.4, 0.5]
    metadata = {
        "kind": "metadata", "format_version": 1, "task": "questions",
        "automaton": {"name": "Game of Life", "boundary": {"kind": "fixed", "state": {"type_id": 0}}},
        "rows": size, "columns": size, "horizon": horizon_steps, "worlds": worlds,
        "base_seed": 100, "densities": densities, "regimes": list(questions.REGIMES),
        "split_counts": {split: splits.count(split) for split in questions.SPLITS},
    }
    lines = [json.dumps(metadata)]
    for world_id, split in enumerate(splits):
        density = densities[world_id % 5]
        grid = (rng.random((size, size)) < density).astype(np.uint8)
        regime, items = answer(grid, horizon_steps)
        lines.append(json.dumps({
            "kind": "world", "world_id": world_id, "seed": 100 + world_id, "split": split,
            "density": density, "initial": grid.tolist(), "initial_alive": int(grid.sum()),
            "regime": regime, "questions": items,
        }))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


class QuestionDatasetTests(unittest.TestCase):
    def test_loader_keeps_world_splits_and_answers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "questions.jsonl"
            write_dataset(path)
            metadata, data = questions.load_questions(path)
            self.assertEqual(sum(len(data[s]["regime"]) for s in questions.SPLITS), 40)
            self.assertEqual(len(data["train"]["grid"]), metadata["split_counts"]["train"])
            unsettled = data["train"]["regime"] == questions.REGIMES.index("unsettled")
            self.assertTrue(np.isnan(data["train"]["settle"][unsettled]).all())
            np.testing.assert_array_equal(data["train"]["count"], data["train"]["final"].sum((1, 2)))

    def test_loader_rejects_a_regime_that_contradicts_the_answers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "questions.jsonl"
            write_dataset(path)
            lines = path.read_text(encoding="utf-8").splitlines()
            record = json.loads(lines[1])
            record["regime"] = "unsettled" if record["regime"] != "unsettled" else "still"
            lines[1] = json.dumps(record)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "do not agree"):
                questions.load_questions(path)

    def test_local_statistics_count_neighbours_with_a_dead_border(self):
        grid = np.zeros((1, 3, 3), dtype=np.uint8)
        grid[0, 1, 0:3] = 1  # blinker
        features = questions.local_statistics(grid)[0]
        self.assertAlmostEqual(float(features.sum()), 1.0, places=6)
        # The center has two live neighbours; the two row ends have one.
        self.assertAlmostEqual(float(features[9 + 2]), 1 / 9, places=6)
        self.assertAlmostEqual(float(features[9 + 1]), 2 / 9, places=6)

    def test_game_of_life_commutes_with_every_symmetry_used_for_augmentation(self):
        rng = np.random.default_rng(0)
        grid = (rng.random((7, 7)) < 0.4).astype(np.uint8)
        views = questions.symmetries(torch.from_numpy(grid), square=True)
        stepped = questions.symmetries(torch.from_numpy(life_step(grid)), square=True)
        self.assertEqual(len(views), 8)
        self.assertEqual(len({tuple(v.flatten().tolist()) for v in views}), 8)
        for view, expected in zip(views, stepped):
            np.testing.assert_array_equal(life_step(view.numpy()), expected.numpy())
        for index in range(8):
            np.testing.assert_array_equal(
                life_step(horizon.dihedral(torch.from_numpy(grid), index).numpy()),
                horizon.dihedral(torch.from_numpy(life_step(grid)), index).numpy(),
            )

    def test_metrics_and_baselines(self):
        metrics = questions.regime_metrics(np.array([0, 1, 1, 3]), np.array([0, 1, 2, 3]))
        self.assertEqual(metrics["accuracy"], 0.75)
        self.assertEqual(metrics["confusion"][1][2], 1)
        self.assertEqual(metrics["extinct_accuracy"], 1.0)
        regression = questions.regression_metrics(np.array([1.0, np.nan, 3.0]), np.array([2.0, 9.0, 3.0]))
        self.assertEqual(regression["examples"], 2)
        self.assertEqual(regression["mae"], 0.5)

    def test_small_run_writes_report_predictions_and_model(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "questions.jsonl"
            write_dataset(path, worlds=60)
            output = Path(directory) / "results"
            args = questions.parse_arguments([
                "--dataset", str(path), "--output", str(output), "--epochs", "2", "--width", "4",
                "--threads", "1",
            ])
            metrics = questions.run(args)
            for name in ("report.md", "metrics.json", "history.csv", "model.pt", "training.png",
                         "confusion.png", "examples.png", "test-predictions.json"):
                self.assertTrue((output / name).exists(), name)
            predictions = json.loads((output / "test-predictions.json").read_text(encoding="utf-8"))
            self.assertEqual(len(predictions), 9)  # 60 worlds: 42 / 9 / 9
            self.assertEqual(sum(map(sum, metrics["cnn"]["regime"]["confusion"])), 9)
            self.assertAlmostEqual(sum(predictions[0]["prediction"]["probabilities"].values()), 1, places=3)
            with self.assertRaises(FileExistsError):
                questions.run(args)


class HorizonTests(unittest.TestCase):
    def test_jump_pairs_stay_inside_each_simulation(self):
        frames = np.arange(2 * 5 * 1 * 2).reshape(2, 5, 1, 2) % 2
        frames = frames.astype(np.uint8)
        inputs, targets = horizon.jump_pairs(frames, 3)
        self.assertEqual(len(inputs), 2 * 2)
        np.testing.assert_array_equal(inputs[2].numpy(), frames[1, 0])
        np.testing.assert_array_equal(targets[2].numpy(), frames[1, 3])

    def test_receptive_field_is_exactly_two_k_plus_one(self):
        for k in (1, 3):
            model = horizon.JumpNet(k, 4, 1)
            row = torch.zeros(1, 21, requires_grad=True)
            model(row)[0, 10].backward()
            reached = torch.nonzero(row.grad[0]).flatten().tolist()
            self.assertTrue(set(reached) <= set(range(10 - k, 11 + k)))

    def test_center_column_uses_only_previous_bits_and_ordered_blocks(self):
        values = (np.arange(400) % 3 == 0).astype(np.uint8)  # periodic: learnable
        args = horizon.parse_arguments(["--center-epochs", "30", "--threads", "1"])
        result = horizon.center_column(values, args, window=6)
        self.assertEqual(result["test_bits"], (400 - 6) - (400 - 6) * 85 // 100)
        self.assertGreater(result["test_accuracy"], 0.95)


if __name__ == "__main__":
    unittest.main()
