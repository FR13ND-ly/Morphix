import argparse
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from universal import (FAMILIES, RuleNet, all_rules, bits_text, load_family, neighbourhood_index,
                       neighbourhoods, reference_next, rule_bits, rule_name, run, wrong_neighbourhoods)

GAME_OF_LIFE = {"family": "life-like", "birth": [3], "survival": [2, 3]}


def write_fixture(path, family="life-like", famous_split="test"):
    rng = np.random.default_rng(0)
    rows, columns = (1, 9) if family == "elementary" else (5, 6)
    held_out = ["Rule 30"] if family == "elementary" else ["B3/S23"]
    splits = ["train"] * 6 + ["validation"] * 2 + ["test"] * 2
    records = []
    for simulation_id, split in enumerate(splits):
        if simulation_id == 9:
            rule, split = ({"family": "elementary", "code": 30} if family == "elementary" else GAME_OF_LIFE), famous_split
        elif family == "elementary":
            rule = {"family": "elementary", "code": simulation_id + 1}
        else:
            rule = {"family": "life-like", "birth": [simulation_id % 9], "survival": [1, simulation_id % 9]}
        _, bits = rule_bits(rule)
        grid = (rng.random((rows, columns)) < 0.5).astype(int)
        frames = [grid.tolist()]
        for _ in range(3):
            grid = reference_next(grid, bits, family)
            frames.append(grid.tolist())
        records.append({"kind": "simulation", "simulation_id": simulation_id, "seed": simulation_id, "split": split,
                        "initial_density": 0.5, "rule": rule, "rule_name": rule_name(family, bits),
                        "generations": frames})
    counts = {split: sum(record["split"] == split for record in records) for split in ("train", "validation", "test")}
    metadata = {"kind": "metadata", "format_version": 1, "task": "next_generation_any_rule", "family": family,
                "rule_bits": FAMILIES[family]["bits"], "rows": rows, "columns": columns, "simulations": 10,
                "steps": 3, "pairs": 30, "held_out_rules": held_out, "split_counts": counts}
    path.write_text("\n".join(json.dumps(item) for item in [metadata, *records]) + "\n", encoding="utf-8")


class UniversalTests(unittest.TestCase):
    def test_rules_become_bits_and_names(self):
        family, bits = rule_bits(GAME_OF_LIFE)
        self.assertEqual(rule_name(family, bits), "B3/S23")
        self.assertEqual(bits_text(family, bits), "000100000 001100000")
        family, bits = rule_bits({"family": "elementary", "code": 30})
        self.assertEqual((rule_name(family, bits), bits_text(family, bits)), ("Rule 30", "00011110"))
        for rule in [{"family": "elementary", "code": 300}, {"family": "life-like", "birth": [9], "survival": []},
                     {"family": "diffusion"}, None]:
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                rule_bits(rule)

    def test_reference_follows_game_of_life_and_rule_30(self):
        _, life = rule_bits(GAME_OF_LIFE)
        blinker = np.zeros((5, 5), dtype=int)
        blinker[2, 1:4] = 1
        self.assertTrue((reference_next(reference_next(blinker, life, "life-like"), life, "life-like") == blinker).all())
        self.assertTrue((reference_next(blinker, life, "life-like") == blinker.T).all())
        _, rule_30 = rule_bits({"family": "elementary", "code": 30})
        self.assertEqual(reference_next([[0, 0, 1, 0, 0]], rule_30, "elementary").tolist(), [[0, 1, 1, 1, 0]])

    def test_each_neighbourhood_points_at_the_bit_that_decides_it(self):
        for family in FAMILIES:
            rules = all_rules(family)[[5, 77, 200]]
            patches = neighbourhoods(family)[:, 0].int().numpy()
            index = neighbourhood_index(family).numpy()
            for bits in rules:
                for patch, bit in zip(patches, index):
                    centre = reference_next(patch, bits, family)[patch.shape[0] // 2, 1]
                    self.assertEqual(centre, bits[bit])

    def test_exhaustive_check_matches_the_network_on_grids(self):
        torch.manual_seed(0)
        model = RuleNet(18, (3, 3), 8).eval()
        rules = all_rules("life-like")[:40]
        wrong = wrong_neighbourhoods(model, "life-like", rules)
        patches = neighbourhoods("life-like")
        decide = neighbourhood_index("life-like")
        with torch.inference_mode():
            for count, bits in zip(wrong, rules):
                rule = torch.tensor([bits] * len(patches), dtype=torch.float32)
                predicted = (model(patches, rule)[:, 0, 1, 1] >= 0).numpy()
                self.assertEqual(count, int((predicted != bits[decide.numpy()].astype(bool)).sum()))

    def test_loader_keeps_famous_rules_in_test(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "life-like.jsonl"
            write_fixture(path)
            metadata, data = load_family(path, "life-like")
            self.assertEqual(data["train"]["frames"].shape, (6, 4, 5, 6))
            self.assertIn("B3/S23", data["test"]["names"])
            write_fixture(path, famous_split="train")
            with self.assertRaises(ValueError):
                load_family(path, "life-like")
            with self.assertRaises(ValueError):
                load_family(path, "elementary")

    def test_short_run_saves_models_metrics_and_report(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            write_fixture(folder / "life-like.jsonl")
            write_fixture(folder / "elementary.jsonl", "elementary")
            args = argparse.Namespace(
                life_like=folder / "life-like.jsonl", elementary=folder / "elementary.jsonl",
                families=list(FAMILIES), output=folder / "out", overwrite=False, epochs=1,
                elementary_epochs=1, width=8, batch_size=8, learning_rate=1e-2, generations=5, seed=1, threads=1)
            results = run(args)
            for family in FAMILIES:
                checkpoint = torch.load(folder / "out" / family / "model.pt", weights_only=True)
                self.assertEqual(checkpoint["rule_bits"], FAMILIES[family]["bits"])
                self.assertEqual(results[family]["evaluation"]["all_rules"]["rules"], 2 ** FAMILIES[family]["bits"])
            self.assertIn("B3/S23", (folder / "out" / "report.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
