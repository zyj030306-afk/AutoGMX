#!/usr/bin/env bash
set -Eeuo pipefail

usage() { echo "Usage: doctor.sh [--gmx PATH] [--project PATH]"; }
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [[ -f "$SCRIPT_DIR/../etc/autogmx-server.env" ]]; then
  # shellcheck disable=SC1091
  source "$SCRIPT_DIR/../etc/autogmx-server.env"
fi
GMX_PATH="${AUTOGMX_GMX:-}"
PROJECT=""
while (($#)); do
  case "$1" in
    --gmx) GMX_PATH="$2"; shift 2 ;;
    --project) PROJECT="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

fail=0
pass() { printf 'PASS  %s\n' "$1"; }
warn() { printf 'WARN  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; fail=1; }

PYTHON="${AUTOGMX_PYTHON:-$(command -v python3 || true)}"
if [[ -n "$PYTHON" ]] && "$PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
  pass "Python 3.10+ ($($PYTHON --version 2>&1))"
else
  fail "Python 3.10+ is not available"
fi
if [[ -n "$PYTHON" ]]; then
  if "$PYTHON" -c 'import yaml, numpy, scipy, psutil' >/dev/null 2>&1; then
    pass "Core Python dependencies import"
  else
    fail "Core Python dependencies are incomplete; run install_server.sh"
  fi
fi

if [[ -z "$GMX_PATH" ]]; then
  GMX_PATH=$(command -v gmx || true)
fi
if [[ -n "$GMX_PATH" && -x "$GMX_PATH" ]]; then
  if "$GMX_PATH" --version >/dev/null 2>&1; then
    pass "GROMACS executable: $GMX_PATH"
  else
    fail "GROMACS exists but --version failed: $GMX_PATH"
  fi
else
  fail "GROMACS executable not found; pass --gmx /path/to/gmx or load the module"
fi

if command -v nvidia-smi >/dev/null 2>&1; then
  if nvidia-smi --query-gpu=name,driver_version --format=csv,noheader >/dev/null 2>&1; then
    pass "NVIDIA GPU visible"
  else
    warn "nvidia-smi exists but the GPU query failed"
  fi
else
  warn "No NVIDIA GPU detected; CPU execution remains supported"
fi
command -v acpype >/dev/null 2>&1 && pass "ACPYPE available" || warn "ACPYPE not found (required only for automatic molecular-ion parameterization)"
command -v antechamber >/dev/null 2>&1 && pass "AmberTools/antechamber available" || warn "AmberTools not found (required only for ACPYPE routes)"

if [[ -n "$PROJECT" ]]; then
  project_dir=$(CDPATH= cd -- "$PROJECT" 2>/dev/null && pwd || true)
  if [[ -n "$project_dir" && -w "$project_dir" ]]; then pass "Project directory writable: $project_dir"; else fail "Project directory is missing or not writable: $PROJECT"; fi
fi
exit "$fail"
