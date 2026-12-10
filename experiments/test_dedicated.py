import json
import re
import tempfile
import unittest
from pathlib import Path

from dedicated import NETWORKS, ROOT, canonical, interpret, load, sandpile_entry, sandpile_report

EXAMPLES = ROOT.parent / "frontend/src/app/simulations/description-examples.ts"


def app_descriptions():
    source = EXAMPLES.read_text(encoding="utf-8")
    crystal = " / ".join(" ".join("cristal" if (r, c) == (10, 10) else "gol" for c in range(21))
                         for r in range(21))
    rows = {"rule30Row": " ".join("viu" if i == 30 else "gol" for i in range(61)),
            "rule110Row": " ".join("viu" if i == 59 else "gol" for i in range(61))}
    found = {}
    for match in re.finditer(r"name: (['\"])(.*?)\1,\s*network: '[^']*',\s*text: `(.*?)`,", source, re.S):
        text = re.sub(r"\$\{\[\.\.\.Array\(21\)\].*?\}", crystal, match.group(3), flags=re.S)
        for key, value in rows.items():
            text = text.replace("${%s}" % key, value)
        found[match.group(2)] = text
    return found


class DedicatedTests(unittest.TestCase):
    def test_the_apps_descriptions_give_the_rules_the_networks_learned(self):
        descriptions = app_descriptions()
        self.assertEqual(len(descriptions), 12)
        for network in NETWORKS:
            with self.subTest(network=network["id"]):
                saved = json.loads((ROOT / "networks" / f"{network['id']}.json").read_text(encoding="utf-8"))
                self.assertEqual(canonical(interpret(network["description"])["automaton"]), canonical(saved))
                for name in network["examples"]:
                    result = interpret(descriptions[name])
                    self.assertEqual(result["status"], "ready")
                    self.assertEqual(canonical(result["automaton"]), canonical(saved))

    def test_loads_only_datasets_exported_from_a_definition(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "data.jsonl"
            path.write_text(json.dumps({"task": "next_generation"}) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load(path)
            path.write_text(json.dumps({"task": "next_generation_values"}) + "\n"
                            + json.dumps({"generations": [[[1]]]}) + "\n", encoding="utf-8")
            metadata, simulations = load(path)
            self.assertEqual((metadata["task"], len(simulations)), ("next_generation_values", 1))

    def test_describes_the_sandpile_network_for_the_catalog(self):
        network = next(n for n in NETWORKS if n["id"] == "sandpile")
        metadata = {
            "value_rule": {"family": "sandpile", "property": "grains", "border": 0.0},
            "automaton": {"object_types": [{"properties": {"grains": {"min_value": 0, "max_value": 1000}}}]},
        }
        report = {"neighborhoods": 4084101, "correct": 4084101, "exact": True, "seen_in_training": 218460,
                  "simulations": 340, "pairs": 3400, "transitions": 870400, "epochs": 14, "best_epoch": 14,
                  "stopped": "exact", "seconds": 81.8, "parameters": 642}
        entry = sandpile_entry(network, metadata, report)
        self.assertEqual(entry["kind"], "sandpile")
        self.assertEqual(entry["rules"], "grains întregi 0–1000, von Neumann")
        self.assertEqual(entry["verified"], "toate cele 4.084.101 vecinătăți cu 0–20 boabe")
        text = sandpile_report(entry, {"dataset": "sandpile.jsonl", "dataset_sha256": "ab" * 32,
                                       "test": {"simulations": 60, "accuracy": 1.0}})
        self.assertIn("4084101 din 4084101 vecinătăți", text)
        self.assertIn("100.00% din celule exacte", text)


if __name__ == "__main__":
    unittest.main()
