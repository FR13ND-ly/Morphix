import argparse
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "ai-service"))

import table_network  # noqa: E402
import value_network  # noqa: E402
from interpreter import interpret  # noqa: E402
from predictor import canonical  # noqa: E402

NETWORKS = [
    {
        "id": "brians-brain", "name": "Brian's Brain", "order": 10, "examples": ["Brian's Brain"],
        "description": """Nume: Brian's Brain;
Tipuri: off, firing, dying;
Vecinătate: Moore;
Margini: circulare;
Inițializare: off 80%, firing 20%;
Regula: dacă este firing, devine dying;
Regula: dacă este dying, devine off;
Regula: dacă este off și are exact 2 vecini firing, devine firing""",
    },
    {
        "id": "cyclic", "name": "Automat ciclic", "order": 11, "examples": ["Automat ciclic"],
        "description": """Nume: Automat ciclic;
Tipuri: s0, s1, s2, s3;
Vecinătate: Moore;
Margini: circulare;
Inițializare: s0 25%, s1 25%, s2 25%, s3 25%;
Regula: dacă este s0 și are cel puțin 2 vecini s1, devine s1;
Regula: dacă este s1 și are cel puțin 2 vecini s2, devine s2;
Regula: dacă este s2 și are cel puțin 2 vecini s3, devine s3;
Regula: dacă este s3 și are cel puțin 2 vecini s0, devine s0""",
    },
    {
        "id": "crystal", "name": "Creștere de cristal", "order": 12, "examples": ["Creștere de cristal"],
        "description": """Nume: Creștere de cristal;
Tipuri: gol, cristal;
Vecinătate: von Neumann;
Margini: fixe gol;
Inițializare: gol 95%, cristal 5%;
Regula: dacă este gol și are exact 1 vecini cristal, devine cristal""",
    },
    {
        "id": "sandpile", "name": "Sandpile", "order": 13, "examples": ["Sandpile"],
        "description": """Nume: Sandpile;
Tipuri: gramada;
Proprietate grains pentru gramada: implicit 0, minim 0, maxim 1000, întreg;
Vecinătate: von Neumann;
Margini: fixe gramada;
Valori inițiale: grains între 0 și 7;
Regula: dacă grains >= 4, scade grains cu 4 și trimite 1 grains fiecarui vecin""",
    },
    {
        "id": "forest-fire", "name": "Incendiu", "order": 20, "examples": ["Incendiu de pădure"],
        "description": """Nume: Incendiu de pădure;
Tipuri: gol, copac, foc;
Vecinătate: von Neumann;
Margini: fixe gol;
Inițializare: gol 20%, copac 78%, foc 2%;
Regula: dacă este foc, devine gol;
Regula: dacă este copac și are cel puțin 1 vecini foc, devine foc;
Regula: dacă este gol, devine copac cu probabilitate 1%""",
    },
    {
        "id": "epidemic", "name": "Epidemie SIR", "order": 21, "examples": ["Epidemie SIR"],
        "description": """Nume: Epidemie SIR;
Tipuri: s, i, r;
Vecinătate: Moore;
Margini: circulare;
Inițializare: s 95%, i 5%;
Regula: dacă este s și are cel puțin 2 vecini i, devine i;
Regula: dacă este i, devine r cu probabilitate 30%""",
    },
]


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def definition(network, folder):
    result = interpret(network["description"])
    if result["status"] != "ready":
        raise ValueError(f"{network['id']}: the parser did not accept the description: {result}")
    path = folder / f"{network['id']}.json"
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(result["automaton"], ensure_ascii=False, indent=2) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
    return path, result["automaton"]


def export(network, automaton_path, args):
    path = args.data / f"{network['id']}.jsonl"
    if not path.exists():
        subprocess.run([
            "cargo", "run", "--release", "--locked", "--manifest-path", str(ROOT.parent / "backend/Cargo.toml"),
            "--bin", "export_dataset", "--", "--definition", str(automaton_path), "--output", str(path),
            "--simulations", str(args.simulations), "--steps", str(args.steps), "--seed", str(args.seed),
        ], check=True)
    return path


def load(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    metadata = json.loads(lines[0])
    if metadata.get("task") not in ("next_generation_table", "next_generation_values"):
        raise ValueError(f"{path} was not exported with --definition")
    simulations = [json.loads(line) for line in lines[1:]]
    return metadata, simulations


def test_generations(model, metadata, simulations):
    table = metadata["table"]
    types, positions, _ = table_network.check_table(table)
    target = table_network.table_targets(table, torch)
    hits = cells = 0
    network_loss = rule_loss = 0.0
    with torch.inference_mode():
        for simulation in simulations:
            grids = torch.tensor(simulation["generations"])
            for before, after in zip(grids[:-1], grids[1:]):
                scores = model.grid_scores(before, metadata["border"])
                hits += int((scores.argmax(dim=-1) == after).sum())
                cells += after.numel()
                index = table_network.neighbourhood_indices(before, types, positions, metadata["border"])
                network_loss -= float(torch.log_softmax(scores, dim=-1).gather(-1, after[..., None]).sum())
                rule_loss -= float(target[index.flatten(), after.flatten()].clamp_min(1e-12).log().sum())
    return {"simulations": len(simulations), "cells": cells, "best_guess_accuracy": hits / cells,
            "network_loss": network_loss / cells, "rule_loss": rule_loss / cells}


def report_text(entry, metrics):
    verification, training, test = entry["verification"], entry["training"], metrics["test"]
    lines = [
        f"# {entry['name']} — rețea dedicată",
        "",
        f"Regula: {entry['rules']}. Tipuri: {', '.join(entry['types'])}.",
        f"Amprenta tabelului: `{entry['fingerprint']}` (aplicația găsește rețeaua după ea).",
        "",
        "## Date",
        f"- Dataset: `data/networks/{metrics['dataset']}` (SHA-256 `{metrics['dataset_sha256'][:16]}…`).",
        f"- Antrenare: {training['simulations']} simulări, {training['pairs']} perechi de generații "
        f"(t → t+1), {training['transitions']} tranziții de celule.",
        f"- Vecinătăți întâlnite la antrenare: {verification['seen_in_training']} din {verification['neighborhoods']}.",
        "",
        "## Rezultate",
        f"- Parametri: {entry['parameters']}; epoci: {training['epochs']}, păstrată epoca {training['best_epoch']} "
        f"({training['seconds']} s pe CPU).",
        f"- Verificare pe toate vecinătățile tabelului: {verification['correct']} din "
        f"{verification['neighborhoods']} corecte" + (
            "." if entry["deterministic"] else
            f" (probabilitățile la cel mult {verification['tolerance']} de ale regulii; "
            f"eroarea maximă {verification['max_error']:.4f}, medie {verification['mean_error']:.4f})."),
        f"- Generațiile de test ({test['simulations']} simulări): alegerea cea mai probabilă a rețelei "
        f"coincide cu simulatorul pe {100 * test['best_guess_accuracy']:.2f}% din celule.",
        f"- Pierderea pe test: rețeaua {test['network_loss']:.4f}, regula însăși {test['rule_loss']:.4f}"
        + (" (cu probabilități, nicio rețea nu poate coborî sub pierderea regulii)." if not entry["deterministic"] else "."),
    ]
    return "\n".join(lines) + "\n"


def sandpile_test(model, metadata, simulations):
    border = metadata["value_rule"]["border"]
    hits = cells = 0
    with torch.inference_mode():
        for simulation in simulations:
            grids = torch.tensor(simulation["generations"], dtype=torch.float32)
            for before, after in zip(grids[:-1], grids[1:]):
                hits += int((model.step(before, border) == after).sum())
                cells += after.numel()
    return {"simulations": len(simulations), "cells": cells, "accuracy": hits / cells}


def sandpile_entry(network, metadata, report):
    rule = metadata["value_rule"]
    definition = metadata["automaton"]["object_types"][0]["properties"][rule["property"]]
    return {
        "id": network["id"], "name": network["name"], "kind": "sandpile", "tag": "dedicată",
        "rules": f"{rule['property']} întregi {definition['min_value']:g}–{definition['max_value']:g}, von Neumann",
        "comparison": "celulă cu celulă, după rotunjire",
        "verified": "toate cele " + table_network.count_text(report["neighborhoods"], "vecinătăți")
                    + f" cu 0–{value_network.VERIFIED_MAX} boabe",
        "examples": network["examples"], "order": network["order"],
        "parameters": report["parameters"],
        "verification": {key: report[key] for key in ("neighborhoods", "correct", "exact", "seen_in_training")},
        "training": {key: report[key] for key in (
            "simulations", "pairs", "transitions", "epochs", "best_epoch", "stopped", "seconds")},
    }


def sandpile_report(entry, metrics):
    verification, training, test = entry["verification"], entry["training"], metrics["test"]
    return "\n".join([
        f"# {entry['name']} — rețea dedicată, pe valori",
        "",
        f"Regula: {entry['rules']}; o celulă cu cel puțin 4 boabe dă câte unul celor 4 vecini.",
        "Aplicația o găsește rulând simulatorul pe lumi aleatoare, nu după numele automatului.",
        "",
        "## Date",
        f"- Dataset: `data/networks/{metrics['dataset']}` (SHA-256 `{metrics['dataset_sha256'][:16]}…`).",
        f"- Antrenare: {training['simulations']} simulări, {training['pairs']} perechi de generații, "
        f"{training['transitions']} tranziții de celule ({verification['seen_in_training']} vecinătăți diferite).",
        "",
        "## Rezultate",
        f"- Parametri: {entry['parameters']}; epoci: {training['epochs']}, păstrată epoca {training['best_epoch']} "
        f"({training['seconds']} s pe CPU).",
        f"- Verificare: {verification['correct']} din {verification['neighborhoods']} vecinătăți cu 0–"
        f"{value_network.VERIFIED_MAX} boabe dau, rotunjit, exact valoarea regulii.",
        f"- Generațiile de test ({test['simulations']} simulări): {100 * test['accuracy']:.2f}% din celule exacte.",
    ]) + "\n"


def train_one(network, args):
    automaton_path, automaton = definition(network, args.definitions)
    dataset = export(network, automaton_path, args)
    metadata, simulations = load(dataset)
    if canonical(metadata["automaton"]) != canonical(automaton):
        raise ValueError(f"{dataset} was exported from another automaton; delete it to export again")
    output = args.output / network["id"]
    if output.exists() and not args.overwrite:
        print(f"{network['id']}: {output} exists (use --overwrite)")
        return
    train = [s["generations"] for s in simulations if s["split"] in ("train", "validation")]
    test = [s for s in simulations if s["split"] == "test"]
    torch.manual_seed(args.seed)

    def progress(update):
        if update["phase"] == "training" and update["epoch"] % 5 == 0:
            print(f"  epoca {update['epoch']}: {update['correct']} din {update['neighborhoods']} vecinătăți corecte")

    if metadata["task"] == "next_generation_values":
        model, report = value_network.train(train, metadata["value_rule"]["border"], epochs=args.epochs,
                                            seconds=args.seconds, seed=args.seed, progress=progress)
        entry = sandpile_entry(network, metadata, report)
        entry["dataset"] = dataset.name
        entry["description"] = network["description"]
        metrics = {"dataset": dataset.name, "dataset_sha256": sha256(dataset), "seed": args.seed,
                   "versions": {"python": sys.version.split()[0], "torch": torch.__version__},
                   "report": {key: value for key, value in report.items() if key != "history"},
                   "test": sandpile_test(model, metadata, test)}
        save = value_network.save
        report_markdown = sandpile_report(entry, metrics)
    else:
        model, report, entry, metrics = table_one(network, metadata, train, test, dataset, args, progress)
        save = table_network.save
        report_markdown = report_text(entry, metrics)
    output.mkdir(parents=True, exist_ok=True)
    save(model, output / "model.pt", torch)
    (output / "network.json").write_text(json.dumps(entry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with open(output / "history.csv", "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=["epoch", "loss", "correct"])
        writer.writeheader()
        writer.writerows(report["history"])
    (output / "report.md").write_text(report_markdown, encoding="utf-8")
    print(f"{network['id']}: {report['correct']} din {report['neighborhoods']} vecinătăți, "
          f"{report['epochs']} epoci, {report['seconds']} s")


def table_one(network, metadata, train, test, dataset, args, progress):
    model, report = table_network.train(metadata["table"], train, metadata["border"], epochs=args.epochs,
                                        seconds=args.seconds, seed=args.seed, progress=progress)
    entry = table_network.entry(network["id"], network["name"], metadata["types"], metadata["border"],
                                metadata["table"], metadata["fingerprint"], report,
                                examples=network["examples"], order=network["order"])
    entry["dataset"] = dataset.name
    entry["description"] = network["description"]
    metrics = {"dataset": dataset.name, "dataset_sha256": sha256(dataset), "seed": args.seed,
               "versions": {"python": sys.version.split()[0], "torch": torch.__version__},
               "report": {key: value for key, value in report.items() if key != "history"},
               "test": test_generations(model, metadata, test)}
    return model, report, entry, metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--networks", nargs="+", choices=[n["id"] for n in NETWORKS], default=[n["id"] for n in NETWORKS])
    parser.add_argument("--definitions", type=Path, default=ROOT / "networks")
    parser.add_argument("--data", type=Path, default=ROOT / "data" / "networks")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "networks")
    parser.add_argument("--simulations", type=int, default=400)
    parser.add_argument("--steps", type=int, default=10)
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--seconds", type=int, default=900)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(args.threads)
    args.data.mkdir(parents=True, exist_ok=True)
    for network in NETWORKS:
        if network["id"] in args.networks:
            train_one(network, args)


if __name__ == "__main__":
    main()
