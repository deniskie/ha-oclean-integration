#!/usr/bin/env bash
# Create or repair the dev virtualenv in <repo>/.venv and install the test deps.
#
# A virtualenv stores absolute paths (pyvenv.cfg, script shebangs), so it breaks
# when the repo is renamed or moved, or when Homebrew removes the Python it was
# built with. This script detects both cases and rebuilds the venv; otherwise it
# only updates the dependencies. Safe to run any time, from any directory.
#
# Usage: scripts/setup-venv.sh [python-executable]   (default: python3)
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
venv="$repo/.venv"
python="${1:-${PYTHON:-python3}}"

healthy() {
  # The interpreter must run, and pip's launcher must point into THIS venv
  # (a stale path means the venv was created elsewhere). pip writes either
  # "#!<venv>/bin/python" or, for long paths and paths with spaces, a
  # "#!/bin/sh" line followed by an exec line that names <venv>/bin/python.
  "$venv/bin/python" -c "import sys" 2>/dev/null || return 1
  head -n 2 "$venv/bin/pip" 2>/dev/null | grep -qF "$venv/bin/python"
}

version_of() { "$1" -c 'import sys; print(*sys.version_info[:3], sep=".")' 2>/dev/null; }

if [[ -d "$venv" ]] && ! healthy; then
  echo "setup-venv: $venv is broken or was created elsewhere – rebuilding"
  rm -rf "$venv"
fi

# An explicitly requested interpreter replaces a venv built with another version.
if [[ -d "$venv" && ( $# -gt 0 || -n "${PYTHON:-}" ) ]]; then
  want="$(version_of "$python")" || { echo "setup-venv: $python not found" >&2; exit 1; }
  have="$(version_of "$venv/bin/python")"
  if [[ "$want" != "$have" ]]; then
    echo "setup-venv: $venv uses Python $have, requested $want – rebuilding"
    rm -rf "$venv"
  fi
fi

if [[ ! -d "$venv" ]]; then
  echo "setup-venv: creating $venv with $("$python" --version 2>&1)"
  "$python" -m venv "$venv"
fi

"$venv/bin/python" -m pip install --quiet --upgrade pip
"$venv/bin/python" -m pip install --quiet -r "$repo/requirements-test.txt"
echo "setup-venv: ready – $("$venv/bin/python" --version), run: .venv/bin/pytest"
