#!/usr/bin/env bash
set -Eeuo pipefail
ROOT=$(CDPATH= cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd "$ROOT"

autogmx_launch_fail() {
  printf 'BOOTSTRAP/FAILED bundle confinement: %s\n' "$1" >&2
  exit 2
}
autogmx_confined_file() {
  local relative="$1"
  local candidate="$ROOT/$relative"
  local parent
  case "$relative" in
    /*|*..*|*\\*) autogmx_launch_fail "unsafe relative path: $relative" ;;
  esac
  [[ ! -L "$candidate" ]] || autogmx_launch_fail "symlinked file rejected: $relative"
  [[ -f "$candidate" ]] || autogmx_launch_fail "required file missing: $relative"
  parent=$(CDPATH= cd -P -- "$(dirname -- "$candidate")" && pwd) ||
    autogmx_launch_fail "parent cannot be resolved: $relative"
  [[ "$parent" == "$ROOT" || "$parent" == "$ROOT/"* ]] ||
    autogmx_launch_fail "file escapes bundle root: $relative"
  printf '%s/%s\n' "$parent" "$(basename -- "$candidate")"
}
autogmx_sha256_file() {
  local target="$1"
  local output
  if [[ -x /usr/bin/sha256sum ]]; then
    output=$(/usr/bin/sha256sum -- "$target") || autogmx_launch_fail "sha256sum failed"
  elif [[ -x /bin/sha256sum ]]; then
    output=$(/bin/sha256sum -- "$target") || autogmx_launch_fail "sha256sum failed"
  elif [[ -x /usr/bin/shasum ]]; then
    output=$(/usr/bin/shasum -a 256 -- "$target") || autogmx_launch_fail "shasum failed"
  else
    autogmx_launch_fail "no approved SHA-256 utility is available"
  fi
  printf '%s\n' "${output%% *}"
}

AUTOGMX_PROFILE_PATH=$(autogmx_confined_file "config/server_profile.yaml")
AUTOGMX_BOOTSTRAP_PATH=$(autogmx_confined_file "server_bootstrap.sh")
AUTOGMX_RUNNER_PATH=$(autogmx_confined_file "launcher/bundle_runner.py")
AUTOGMX_VERIFY_PATH=$(autogmx_confined_file "launcher/bundle_verify.py")
AUTOGMX_MANIFEST_PATH=$(autogmx_confined_file "manifest.json")
[[ "$(autogmx_sha256_file "$AUTOGMX_PROFILE_PATH")" == "__AUTOGMX_PROFILE_SHA256__" ]] ||
  autogmx_launch_fail "server_profile.yaml changed; re-export is required"
[[ "$(autogmx_sha256_file "$AUTOGMX_BOOTSTRAP_PATH")" == "__AUTOGMX_BOOTSTRAP_SHA256__" ]] ||
  autogmx_launch_fail "server_bootstrap.sh integrity mismatch"
[[ "$(autogmx_sha256_file "$AUTOGMX_VERIFY_PATH")" == "__AUTOGMX_VERIFIER_SHA256__" ]] ||
  autogmx_launch_fail "bundle_verify.py integrity mismatch"
[[ "$(autogmx_sha256_file "$AUTOGMX_MANIFEST_PATH")" == "__AUTOGMX_MANIFEST_SHA256__" ]] ||
  autogmx_launch_fail "manifest.json integrity mismatch"
export AUTOGMX_BUNDLE_ROOT="$ROOT"
export AUTOGMX_PROFILE_PATH AUTOGMX_BOOTSTRAP_PATH AUTOGMX_RUNNER_PATH AUTOGMX_VERIFY_PATH AUTOGMX_MANIFEST_PATH
export AUTOGMX_EXPECTED_PROFILE_SHA256="__AUTOGMX_PROFILE_SHA256__"
export AUTOGMX_EXPECTED_BOOTSTRAP_SHA256="__AUTOGMX_BOOTSTRAP_SHA256__"
export AUTOGMX_EXPECTED_MANIFEST_SHA256="__AUTOGMX_MANIFEST_SHA256__"
export AUTOGMX_BOOTSTRAP_DIGEST="__AUTOGMX_BOOTSTRAP_DIGEST__"
source "$AUTOGMX_BOOTSTRAP_PATH"
operation="run"
if [[ $# -gt 0 ]]; then
  case "$1" in
    --check) operation="check"; shift ;;
    --dry-run) operation="dry-run"; shift ;;
    check|dry-run|run|status|resume) operation="$1"; shift ;;
    --help|-h)
      printf '%s\n' 'Usage: bash run.sh [--check|--dry-run]' 'No option runs the target AutoGMX workflow.'
      exit 0
      ;;
    *)
      echo "unsupported run.sh option: $1 (use --check or --dry-run)" >&2
      exit 2
      ;;
  esac
fi
exec "$PYTHON" "$ROOT/launcher/bundle_runner.py" "$operation" "$@"
