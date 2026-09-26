#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
COMMAND="${1:-resume}"
if (($#)); then shift; fi
case "$COMMAND" in
  run|resume|prepare|parameterize|heme|benchmark|analyze)
    echo "Direct production workflow execution is disabled in autogmx-run; submit a portable bundle so its execution backend dispatches an autogmx-server worker." >&2
    exit 2
    ;;
esac
LOG_FILE=""
ARGS=()
while (($#)); do
  case "$1" in
    --log) LOG_FILE="$2"; shift 2 ;;
    --project)
      PROJECT_PATH="$2"
      if [[ -d "$PROJECT_PATH" ]]; then
        if [[ -f "$PROJECT_PATH/config/project.yaml" ]]; then
          PROJECT_PATH="$PROJECT_PATH/config/project.yaml"
        elif [[ -f "$PROJECT_PATH/project.yaml" ]]; then
          PROJECT_PATH="$PROJECT_PATH/project.yaml"
        else
          echo "Project directory has no config/project.yaml or project.yaml: $2" >&2
          exit 2
        fi
      fi
      ARGS+=("--config" "$PROJECT_PATH")
      shift 2
      ;;
    *) ARGS+=("$1"); shift ;;
  esac
done
if [[ -n "$LOG_FILE" ]]; then
  mkdir -p "$(dirname -- "$LOG_FILE")"
  exec "$SCRIPT_DIR/autogmx-server" "$COMMAND" "${ARGS[@]}" 2>&1 | tee -a "$LOG_FILE"
else
  exec "$SCRIPT_DIR/autogmx-server" "$COMMAND" "${ARGS[@]}"
fi
