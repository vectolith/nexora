#!/usr/bin/env python3
"""Create a clean source archive and SHA-256 sidecar for Nexora."""
from __future__ import annotations
import hashlib
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT.parent / "nexora-acceptance-candidate.zip"
EXCLUDED_PARTS = {".git", ".pytest_cache", "__pycache__", "node_modules", ".venv", "venv", "dist", "build"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".db", ".sqlite", ".sqlite3"}
files = []
for path in ROOT.rglob("*"):
    if not path.is_file():
        continue
    relative = path.relative_to(ROOT)
    if any(part in EXCLUDED_PARTS for part in relative.parts):
        continue
    if path.suffix in EXCLUDED_SUFFIXES or path.name == ".env":
        continue
    files.append(relative.as_posix())
files.sort()
(ROOT / "FILE_MANIFEST.txt").write_text(
    "Nexora source manifest (generated; not a production acceptance certificate)\n"
    + "\n".join(files) + "\n"
)
files.append("FILE_MANIFEST.txt")
files = sorted(set(files))
with zipfile.ZipFile(OUTPUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
    for name in files:
        archive.write(ROOT / name, f"nexora/{name}")
digest = hashlib.sha256(OUTPUT.read_bytes()).hexdigest()
(OUTPUT.with_suffix(OUTPUT.suffix + ".sha256")).write_text(f"{digest}  {OUTPUT.name}\n")
print(f"archive={OUTPUT}")
print(f"files={len(files)}")
print(f"bytes={OUTPUT.stat().st_size}")
print(f"sha256={digest}")
