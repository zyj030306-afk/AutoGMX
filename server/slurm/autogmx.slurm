#!/usr/bin/env bash
# Copy this file, set PROJECT_CONFIG, then submit with: sbatch autogmx.slurm
#SBATCH --job-name=autogmx
#SBATCH --cpus-per-task=8
#SBATCH --mem=32G
#SBATCH --time=48:00:00
#SBATCH --output=logs/autogmx-%j.out
#SBATCH --error=logs/autogmx-%j.err
##SBATCH --gres=gpu:1

set -Eeuo pipefail
: "${PROJECT_CONFIG:?Set PROJECT_CONFIG to the server-side project.yaml path}"
: "${EXECUTION_ID:?Set EXECUTION_ID to the persisted AutoGMX execution instance ID}"
AUTOGMX_BIN="${AUTOGMX_BIN:-$HOME/autogmx-runtime/bin/autogmx-run}"
AUTOGMX_STAGE="${AUTOGMX_STAGE:-worker}"
mkdir -p logs
if [[ -n "${CUDA_VISIBLE_DEVICES:-}" ]]; then
  echo "CUDA_VISIBLE_DEVICES=$CUDA_VISIBLE_DEVICES"
fi
worker_args=(worker --project "$PROJECT_CONFIG" --execution-id "$EXECUTION_ID" --stage "$AUTOGMX_STAGE")
if [[ "${AUTOGMX_RESUME:-0}" == "1" ]]; then
  worker_args+=(--resume)
fi
srun "$AUTOGMX_BIN" "${worker_args[@]}" --log "logs/project-${SLURM_JOB_ID}.log"
