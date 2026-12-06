"""Build and verify a source/data/model/conversation archive of the final app."""
import argparse
import hashlib
import json
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
from package import check_results, collect_files

PREFIX = "morphix-final"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def files():
    selected = set(collect_files())  # L11 allowlist: engine, experiments, data, results.
    selected.add(ROOT / "README.md")
    selected.update(ROOT / name for name in (".gitignore", "backend/.gitignore", "backend/.env.example"))
    selected.update((ROOT / "scripts").glob("*.py"))
    selected.update((ROOT / "ai-service").glob("*.py"))
    selected.add(ROOT / "ai-service/README.md")
    frontend = ROOT / "frontend"
    selected.update(frontend / name for name in ("package.json", "package-lock.json", "angular.json",
                    "tsconfig.json", "tsconfig.app.json", "tsconfig.spec.json", "proxy.conf.json",
                    ".postcssrc.json", "README.md", ".editorconfig", ".prettierrc", ".gitignore",
                    ".vscode/extensions.json", ".vscode/launch.json", ".vscode/tasks.json"))
    for folder in ("src", "public"):
        selected.update(path for path in (frontend / folder).rglob("*") if path.is_file())
    for name in ("conversation.json", "conversation.html"):
        path = ROOT / "experiments/interactions" / name
        if not path.is_file(): raise ValueError(f"Missing public conversation export: {path}")
        selected.add(path)
    for path in selected:
        if not path.is_file() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Missing file or file outside repository: {path}")
    return sorted(selected)


def verify(path):
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read(f"{PREFIX}/FINAL-MANIFEST.json"))
        expected = {f"{PREFIX}/{row['path']}" for row in manifest["files"]} | {f"{PREFIX}/FINAL-MANIFEST.json"}
        if set(archive.namelist()) != expected or len(archive.namelist()) != len(expected):
            raise ValueError("Archive file list differs from manifest")
        for row in manifest["files"]:
            data = archive.read(f"{PREFIX}/{row['path']}")
            if len(data) != row["bytes"] or sha256(data) != row["sha256"]:
                raise ValueError(f"Archive checksum differs: {row['path']}")
    return manifest


def build(output):
    if output.exists(): raise ValueError("Archive exists; choose a different --output")
    datasets = check_results()
    selected = files()
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True))
    except (OSError, subprocess.CalledProcessError):
        revision, dirty = None, None
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in selected:
            relative = path.relative_to(ROOT).as_posix()
            data = path.read_bytes()
            archive.writestr(f"{PREFIX}/{relative}", data)
            rows.append({"path": relative, "bytes": len(data), "sha256": sha256(data)})
        manifest = {"scope": "Final Morphix app, L11 datasets/models and public interactions",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "git_revision": revision, "working_tree_dirty": dirty,
                    "dataset_sha256": datasets, "interactions_included": True, "files": rows}
        archive.writestr(f"{PREFIX}/FINAL-MANIFEST.json", json.dumps(manifest, indent=2))
    verify(output)
    print(f"Verified {len(rows)} files, {output.stat().st_size / 1024**2:.1f} MiB: {output.resolve()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "experiments/deliverables/morphix-final.zip")
    args = parser.parse_args()
    try:
        build(args.output)
    except (ValueError, KeyError, OSError, zipfile.BadZipFile) as error:
        raise SystemExit(f"Final package failed: {error}") from error
