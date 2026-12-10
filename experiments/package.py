"""Package the source, datasets and completed L11 experiments in a verified ZIP."""

import argparse
import hashlib
import json
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PREFIX = "morphix-l11"
UNIVERSAL = ("life-like", "elementary")
DEDICATED = ("brians-brain", "cyclic", "crystal", "sandpile", "forest-fire", "epidemic")
DATASETS = ("game-of-life.jsonl", "game-of-life-10x10.jsonl",
            "game-of-life-40x40.jsonl", "diffusion.jsonl",
            "game-of-life-questions.jsonl", "rule-30.jsonl", "rule-30-center.jsonl",
            *(f"{name}.jsonl" for name in UNIVERSAL),
            *(f"networks/{name}.jsonl" for name in DEDICATED))
RESULTS = ("game-of-life", "extended", "diffusion", "demo", "demo-generation10",
           "questions", "horizon", "universal", "networks")

INSTRUCTIONS = """MORPHIX — LIVRABIL L11

Acest pachet include generatorul și motorul Rust, sursele Python, cele patru
dataseturi, modelele antrenate, rapoartele și graficele experimentelor.

ÎNCEPE CU:
  experiments/README.md
  experiments/results/extended/report.md
  experiments/results/diffusion/report.md

Game of Life: clasificare binară, trei seed-uri de antrenare, trei dimensiuni
de grilă, predicții la un pas și evoluție autonomă pe 50 de pași.
Difuzie: regresie a temperaturilor și evoluție autonomă pe 50 de pași.
Întrebări: din generația 0, regimul la N = 100 (dispare / stabilă / oscilează /
nestabilizată), numărul de celule vii și generația repetiției, etichetate de
analizorul exact (results/questions/report.md).
Salt peste k pași: Game of Life și Rule 30, t → t+k, plus coloana centrală
Rule 30 (results/horizon/report.md).
Rețele universale: o singură rețea pentru toate regulile B/S (Moore, 2 tipuri)
și una pentru toate cele 256 de reguli elementare; regula intră ca biți
(results/universal/report.md).
Rețele dedicate: câte una pentru Brian's Brain, automatul ciclic, creșterea de
cristal, Sandpile, incendiul de pădure și epidemia SIR, antrenate numai pe
generațiile simulatorului (results/networks/*/report.md).

MEDIUL FOLOSIT: Windows, Python 3.14, Rust, PyTorch pentru CPU.
Din directorul morphix-l11 extras, în PowerShell:

  python -m venv experiments/.venv
  ./experiments/.venv/Scripts/python.exe -m pip install -r experiments/requirements.txt
  ./experiments/.venv/Scripts/python.exe -m unittest discover -s experiments -v
  cargo test --manifest-path backend/Cargo.toml --bin export_dataset

DEMONSTRAȚIE FĂRĂ ANTRENARE:
  ./experiments/.venv/Scripts/python.exe experiments/predict.py
Se actualizează numai imaginea și JSON-ul din results/demo.

REPRODUCERE FĂRĂ ÎNLOCUIREA REZULTATELOR EXISTENTE:
  ./experiments/.venv/Scripts/python.exe experiments/run_experiments.py --output experiments/results/extended-reproduced
  ./experiments/.venv/Scripts/python.exe experiments/diffusion.py --output experiments/results/diffusion-reproduced

Scriptul seriei refolosește rularea inițială pentru seed 42 dacă datele și
setările coincid. Pentru a reantrena toate cele trei modele, adaugă:
  --reuse-from experiments/results/no-existing-run

Generarea din Rust și opțiunile sunt explicate în experiments/README.md.
Datele sunt deja incluse; nu trebuie regenerate pentru demonstrație.
Instalarea bibliotecilor și a dependențelor Rust necesită internet dacă nu
sunt deja disponibile local. Experimentele rulează apoi pe CPU.
Evaluarea L11 funcționează independent de interfață, server și baza de date.

INTEGRITATE:
L11-MANIFEST.json listează fiecare fișier și suma sa SHA-256. Arhiva a fost
verificată după creare, inclusiv conținutul comparat cu manifestul.
Adresele absolute din rezultatele originale sunt informații de proveniență;
scripturile calculează directoarele pornind de la propria lor locație.

CONVERSAȚII CU ASISTENȚII:
Consultă câmpul interactions_included din manifest. Pentru completarea
documentației cerute de proiect, adaugă exporturile conversațiilor prin
opțiunea --interactions a scriptului experiments/package.py.
"""


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def collect_files():
    files = {ROOT / "backend" / name for name in ("Cargo.toml", "Cargo.lock", "README.md")}
    for folder, suffix in (("src", ".rs"), ("tests", ".rs"),
                           ("migrations", ".sql"), ("examples", ".json")):
        files.update((ROOT / "backend" / folder).rglob(f"*{suffix}"))
    for pattern in ("*.py", "README.md", "requirements.txt", "networks/*.json"):
        files.update((ROOT / "experiments").glob(pattern))
    files.update(ROOT / "ai-service" / name for name in ("table_network.py", "value_network.py"))
    files.update(ROOT / "experiments/data" / name for name in DATASETS)
    for result in RESULTS:
        folder = ROOT / "experiments/results" / result
        files.update(path for path in folder.rglob("*")
                     if path.suffix in {".json", ".pt", ".csv", ".png", ".md"})
    for path in files:
        if not path.is_file() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Missing file or file outside project: {path}")
    return sorted(files)


def check_results():
    required = ["game-of-life/model.pt", "game-of-life/metrics.json", "game-of-life/report.md",
                "extended/report.md", "extended/summary.json", "extended/comparison.png",
                "extended/seed-123/model.pt", "extended/seed-2026/model.pt",
                "diffusion/report.md", "diffusion/model.pt", "diffusion/metrics.json",
                "diffusion/heatmaps.png", "diffusion/training-and-rollout.png",
                "questions/report.md", "questions/model.pt", "questions/metrics.json",
                "horizon/report.md", "horizon/metrics.json", "horizon/horizon.png",
                "universal/report.md",
                *(f"universal/{name}/{file}" for name in UNIVERSAL for file in ("model.pt", "metrics.json")),
                *(f"networks/{name}/{file}" for name in DEDICATED
                  for file in ("model.pt", "metrics.json", "network.json", "report.md"))]
    for name in required:
        if not (ROOT / "experiments/results" / name).is_file():
            raise ValueError(f"Run the experiment first: missing results/{name}")
    hashes = {name: sha256(ROOT / "experiments/data" / name) for name in DATASETS}
    result_root = ROOT / "experiments/results"
    life = json.loads((result_root / "game-of-life/metrics.json").read_text(encoding="utf-8"))
    diffusion = json.loads((result_root / "diffusion/metrics.json").read_text(encoding="utf-8"))
    extended = json.loads((result_root / "extended/summary.json").read_text(encoding="utf-8"))
    if (life["dataset_sha256"] != hashes["game-of-life.jsonl"]
        or diffusion["dataset_sha256"] != hashes["diffusion.jsonl"]
        or extended["training_dataset_sha256"] != hashes["game-of-life.jsonl"]):
        raise ValueError("Datasets differ from those used to produce the results")
    questions = json.loads((result_root / "questions/metrics.json").read_text(encoding="utf-8"))
    if questions["summary"]["dataset_sha256"] != hashes["game-of-life-questions.jsonl"]:
        raise ValueError("Question dataset differs from the one used by results/questions")
    horizon = json.loads((result_root / "horizon/metrics.json").read_text(encoding="utf-8"))
    for item in horizon["summary"]["datasets"].values():
        if item["sha256"] != hashes[item["path"]]:
            raise ValueError(f"Dataset differs from the one used by results/horizon: {item['path']}")
    for folder, names, prefix in (("universal", UNIVERSAL, ""), ("networks", DEDICATED, "networks/")):
        for name in names:
            metrics = json.loads((result_root / folder / name / "metrics.json").read_text(encoding="utf-8"))
            recorded = metrics.get("dataset_sha256") or metrics["summary"]["dataset_sha256"]
            if recorded != hashes[f"{prefix}{name}.jsonl"]:
                raise ValueError(f"Dataset differs from the one used by results/{folder}/{name}")
    for run in extended["runs"]:
        for size, evaluation in run["evaluations"].items():
            filename = "game-of-life.jsonl" if size == "20x20" else f"game-of-life-{size}.jsonl"
            if evaluation["dataset_sha256"] != hashes[filename]:
                raise ValueError(f"Evaluation dataset differs for seed {run['seed']}, size {size}")
    return hashes


def verify_package(path):
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read(f"{PREFIX}/L11-MANIFEST.json"))
        expected = {f"{PREFIX}/{row['path']}" for row in manifest["files"]}
        expected.add(f"{PREFIX}/L11-MANIFEST.json")
        if set(archive.namelist()) != expected or len(archive.namelist()) != len(expected):
            raise ValueError("Archive file list differs from manifest")
        for row in manifest["files"]:
            name = f"{PREFIX}/{row['path']}"
            if archive.getinfo(name).file_size != row["bytes"]:
                raise ValueError(f"Archive size differs for {name}")
            with archive.open(name) as source:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
            if digest != row["sha256"]:
                raise ValueError(f"Archive checksum differs for {name}")
    return manifest


def build_package(args):
    if args.output.exists():
        raise ValueError("Output archive already exists; choose a new --output")
    for path in args.interactions:
        if not path.is_file() or path.resolve() == args.output.resolve():
            raise ValueError(f"Invalid conversation export: {path}")
    hashes = check_results()
    files = collect_files()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with zipfile.ZipFile(args.output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in files:
            relative = path.relative_to(ROOT).as_posix()
            archive.write(path, f"{PREFIX}/{relative}")
            rows.append({"path": relative, "bytes": path.stat().st_size, "sha256": sha256(path)})
        instructions = INSTRUCTIONS.encode("utf-8")
        archive.writestr(f"{PREFIX}/README-L11.txt", instructions)
        rows.append({"path": "README-L11.txt", "bytes": len(instructions),
                     "sha256": hashlib.sha256(instructions).hexdigest()})
        for index, path in enumerate(args.interactions):
            relative = f"interactions/{index + 1}-{path.name}"
            archive.write(path, f"{PREFIX}/{relative}")
            rows.append({"path": relative, "bytes": path.stat().st_size, "sha256": sha256(path)})
        manifest = {"scope": "L11: Rust generator and NN experiments",
                    "interactions_included": bool(args.interactions), "dataset_sha256": hashes,
                    "files": rows}
        archive.writestr(f"{PREFIX}/L11-MANIFEST.json", json.dumps(manifest, indent=2, ensure_ascii=False))
    manifest = verify_package(args.output)
    print(f"Verified {len(manifest['files'])} files in {args.output}")
    print(f"Archive size: {args.output.stat().st_size / 1024**2:.1f} MiB")
    print(f"Archive SHA-256: {sha256(args.output)}")
    print(f"Conversation exports included: {manifest['interactions_included']}")


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/deliverables/morphix-l11.zip")
    parser.add_argument("--interactions", type=Path, nargs="*", default=[])
    return parser.parse_args()


if __name__ == "__main__":
    try:
        build_package(parse_arguments())
    except (ValueError, KeyError, OSError, zipfile.BadZipFile) as error:
        raise SystemExit(f"Packaging failed: {error}") from error
