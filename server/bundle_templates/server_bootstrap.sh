#!/usr/bin/env bash
set -Eeuo pipefail

AUTOGMX_BOOTSTRAP_CONTEXT="bootstrap initialization"
autogmx_bootstrap_error() {
  local rc="$1"
  trap - ERR
  printf 'BOOTSTRAP/FAILED %s (exit %s)\n' "$AUTOGMX_BOOTSTRAP_CONTEXT" "$rc" >&2
  exit "$rc"
}
trap 'autogmx_bootstrap_error "$?"' ERR

if [[ -z "${AUTOGMX_BUNDLE_ROOT:-}" || -z "${AUTOGMX_PROFILE_PATH:-}" ]] ||
   ! declare -F autogmx_sha256_file >/dev/null 2>&1; then
  echo "BOOTSTRAP/FAILED trusted launcher/profile binding is unavailable" >&2
  exit 2
fi
if [[ "${AUTOGMX_EXPECTED_PROFILE_SHA256:-}" != "__AUTOGMX_PROFILE_SHA256__" ]] ||
   [[ "$(autogmx_sha256_file "$AUTOGMX_PROFILE_PATH")" != "__AUTOGMX_PROFILE_SHA256__" ]]; then
  echo "BOOTSTRAP/FAILED server_profile.yaml changed; explicit re-export is required" >&2
  exit 2
fi
if [[ "${AUTOGMX_BOOTSTRAP_DIGEST:-}" != "__AUTOGMX_BOOTSTRAP_DIGEST__" ]]; then
  echo "BOOTSTRAP/FAILED canonical bootstrap digest binding mismatch" >&2
  exit 2
fi

autogmx_require_module_function() {
  local initialization_context="$1"
  local previous_context="$AUTOGMX_BOOTSTRAP_CONTEXT"
  if [[ "$(type -t module 2>/dev/null || true)" != "function" ]]; then
    local -a candidates=()
    [[ -n "${MODULESHOME:-}" ]] && candidates+=("$MODULESHOME/init/bash")
    [[ -n "${LMOD_ROOT:-}" ]] && candidates+=("$LMOD_ROOT/init/bash")
    candidates+=("/usr/share/modules/init/bash" "/etc/profile.d/modules.sh")
    local candidate
    for candidate in "${candidates[@]}"; do
      if [[ -f "$candidate" ]]; then
        AUTOGMX_BOOTSTRAP_CONTEXT="$initialization_context"
        # shellcheck disable=SC1090
        source "$candidate"
        if [[ "$(type -t module 2>/dev/null || true)" == "function" ]]; then
          AUTOGMX_BOOTSTRAP_CONTEXT="$previous_context"
          return 0
        fi
      fi
    done
  fi
  if [[ "$(type -t module 2>/dev/null || true)" != "function" ]]; then
    AUTOGMX_BOOTSTRAP_CONTEXT="$initialization_context"
    echo "BOOTSTRAP/FAILED $initialization_context: Environment Modules/Lmod function is unavailable" >&2
    exit 2
  fi
  AUTOGMX_BOOTSTRAP_CONTEXT="$previous_context"
}

# Rendered literally from the single ordered config/server_profile.yaml
# bootstrap.steps list.  The exporter never sorts or groups these steps.
__AUTOGMX_BOOTSTRAP_STEPS__

AUTOGMX_BOOTSTRAP_CONTEXT="Python/AutoGMX discovery"

if [[ -z "${PYTHON:-}" ]]; then
  configured_python=__AUTOGMX_CONFIGURED_PYTHON__
  if [[ -n "$configured_python" ]]; then
    PYTHON="$configured_python"
  else
    PYTHON="${AUTOGMX_PYTHON:-$(command -v python3 || command -v python || true)}"
  fi
fi
if [[ -z "${PYTHON:-}" ]]; then
  echo "REQUIRED/MISSING Python: set python.executable in config/server_profile.yaml or AUTOGMX_PYTHON" >&2
  exit 2
fi
if [[ "$PYTHON" == */* ]]; then
  if [[ ! -f "$PYTHON" || ! -x "$PYTHON" ]]; then
    echo "REQUIRED/MISSING Python executable file: $PYTHON" >&2
    exit 2
  fi
else
  if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "REQUIRED/MISSING Python executable: $PYTHON" >&2
    exit 2
  fi
  PYTHON="$(command -v "$PYTHON")"
  if [[ ! -f "$PYTHON" || ! -x "$PYTHON" ]]; then
    echo "REQUIRED/MISSING Python executable file: $PYTHON" >&2
    exit 2
  fi
fi
export PYTHON
if [[ -z "${AUTOGMX_EXPECTED_MANIFEST_SHA256:-}" ]] ||
   [[ -z "${AUTOGMX_EXPECTED_BOOTSTRAP_SHA256:-}" ]]; then
  echo "BOOTSTRAP/FAILED trusted launcher hash binding is unavailable" >&2
  exit 2
fi
export AUTOGMX_BOOTSTRAP_HANDOFF="${AUTOGMX_EXPECTED_MANIFEST_SHA256}:${AUTOGMX_EXPECTED_PROFILE_SHA256}:${AUTOGMX_EXPECTED_BOOTSTRAP_SHA256}:${AUTOGMX_BOOTSTRAP_DIGEST}"
trap - ERR
