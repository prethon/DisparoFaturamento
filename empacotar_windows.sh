#!/usr/bin/env bash
set -euo pipefail

# Gera um arquivo ZIP limpo contendo apenas o necessário para levar ao Windows
BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_ZIP="$BASE_DIR/DisparoFaturamento_Windows.zip"

python3 - "$BASE_DIR" "$OUT_ZIP" <<'PY'
import os
import sys
import zipfile
from pathlib import Path

base_dir = Path(sys.argv[1]).resolve()
out_zip = Path(sys.argv[2]).resolve()

exclude_dirs = {
    ".venv",
    ".pw-browsers",
    ".pw-session-wpp",
    "downloads",
    "logs",
    "__pycache__",
    ".git",
}
exclude_files = {
    ".DS_Store",
    out_zip.name,
}
exclude_exts = {".pyc", ".pyo", ".zip"}

if out_zip.exists():
    out_zip.unlink()

count = 0
with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk(base_dir):
        dirs[:] = [d for d in dirs if d not in exclude_dirs]
        root_path = Path(root)
        for filename in sorted(files):
            if filename in exclude_files:
                continue
            file_path = root_path / filename
            if file_path.suffix.lower() in exclude_exts:
                continue
            arcname = Path("DisparoFaturamento") / file_path.relative_to(base_dir)
            zf.write(file_path, arcname)
            count += 1

size_kb = out_zip.stat().st_size / 1024
print(f"ZIP criado com sucesso: {out_zip} ({count} arquivos, {size_kb:.1f} KB)")
PY
