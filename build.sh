#!/usr/bin/env bash
# Builds dist/gimp-a4-poster-<version>.zip from this folder.
set -euo pipefail
cd "$(dirname "$0")"
VER="$(grep -oP "^__version__ = '\K[^']+" a4-poster-print/a4-poster-print.py)"
OUT="dist/gimp-a4-poster-$VER.zip"
mkdir -p dist && rm -f "$OUT"
python3 - "$OUT" "$VER" <<'PY'
import sys, zipfile, os
out, ver = sys.argv[1], sys.argv[2]
top = 'gimp-a4-poster-%s/' % ver
files = [('README.md', 0o644), ('LICENSE', 0o644), ('install.sh', 0o755),
         ('install.ps1', 0o644), ('install.bat', 0o644), ('CHANGELOG.md', 0o644),
         ('a4-poster-print/a4-poster-print.py', 0o755)]
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for path, mode in files:
        info = zipfile.ZipInfo(top + path, date_time=(2026, 12, 19, 12, 0, 0))
        info.external_attr = (0o100000 | mode) << 16      # regular file + perms
        info.compress_type = zipfile.ZIP_DEFLATED
        with open(path, 'rb') as f:
            z.writestr(info, f.read())
print(out)
PY
