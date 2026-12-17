#!/bin/bash
# RHOAI E2E on ephemeral OpenShift: bootstrap operators, deploy in-cluster KServe vLLM,
# then library-mode Lightspeed Stack + behave (Konflux / local entry point).
#
# Phases (RHOAI_PIPELINE_PHASE):
#   all (default) — bootstrap in-cluster vLLM when VLLM_URL is unset, then pipeline-konflux.sh
#   bootstrap     — operators + KServe vLLM only; optional VLLM_URL_FILE / VLLM_API_KEY_FILE
#   e2e           — require preset VLLM_URL; pipeline-konflux.sh only (local re-runs)
set -euo pipefail
trap 'echo "❌ Pipeline failed at line $LINENO"; exit 1' ERR

export RUNNING_PROW=true
export E2E_KONFLUX_E2E="${E2E_KONFLUX_E2E:-1}"
export E2E_DEPLOYMENT_MODE=library
export E2E_LIGHTSPEED_CONFIG_DIR="${E2E_LIGHTSPEED_CONFIG_DIR:-tests/e2e/configuration/library-mode}"

PIPELINE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$PIPELINE_DIR/../../.." && pwd)"
NAMESPACE="${NAMESPACE:-e2e-rhoai-dsc}"
export NAMESPACE
RHOAI_PIPELINE_PHASE="${RHOAI_PIPELINE_PHASE:-all}"
MODEL_NAME="${VLLM_MODEL:-meta-llama/Llama-3.1-8B-Instruct}"
export VLLM_MODEL="$MODEL_NAME"
QUIET="${QUIET:-0}"
log() { [ "$QUIET" != "1" ] && echo "$@"; }

_read_secret_file() {
  local dir="$1"
  if [[ -d "$dir" ]]; then
    shopt -s nullglob
    for _f in "$dir"/*; do
      [[ -f "$_f" ]] && cat "$_f" && return 0
    done
    shopt -u nullglob
  fi
  return 1
}

#========================================
# 1. CREDENTIALS (Konflux mounts + optional env)
#========================================
log "===== Setting up environment variables ====="

if [[ -z "${HUGGING_FACE_HUB_TOKEN:-}" ]]; then
  HUGGING_FACE_HUB_TOKEN="$(_read_secret_file /var/run/huggingface 2>/dev/null || true)"
fi
if [[ -z "${HUGGING_FACE_HUB_TOKEN:-}" && -r /opt/aws-credentials/HUGGING_FACE_HUB_TOKEN ]]; then
  HUGGING_FACE_HUB_TOKEN="$(cat /opt/aws-credentials/HUGGING_FACE_HUB_TOKEN)"
fi
export HUGGING_FACE_HUB_TOKEN

if [[ -z "${VLLM_API_KEY:-}" ]]; then
  VLLM_API_KEY="$(_read_secret_file /var/run/vllm 2>/dev/null || true)"
fi
if [[ -z "${VLLM_API_KEY:-}" ]]; then
  VLLM_API_KEY="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')"
fi
export VLLM_API_KEY

if [[ -z "${OPENAI_API_KEY:-}" && -r /var/run/openai/openai-api-key ]]; then
  export OPENAI_API_KEY="$(cat /var/run/openai/openai-api-key)"
fi
if [[ -z "${QUAY_ROBOT_NAME:-}" && -d /var/run/quay-aipcc-name ]]; then
  shopt -s nullglob
  for _f in /var/run/quay-aipcc-name/*; do
    [[ -f "$_f" ]] && export QUAY_ROBOT_NAME="$(cat "$_f")" && break
  done
  shopt -u nullglob
fi
if [[ -z "${QUAY_ROBOT_PASSWORD:-}" && -d /var/run/quay-aipcc-password ]]; then
  shopt -s nullglob
  for _f in /var/run/quay-aipcc-password/*; do
    [[ -f "$_f" ]] && export QUAY_ROBOT_PASSWORD="$(cat "$_f")" && break
  done
  shopt -u nullglob
fi

[[ -n "${HUGGING_FACE_HUB_TOKEN:-}" ]] && log "✅ HUGGING_FACE_HUB_TOKEN is set" || {
  echo "❌ Missing HUGGING_FACE_HUB_TOKEN"
  exit 1
}
[[ -n "$VLLM_API_KEY" ]] && log "✅ VLLM_API_KEY is set" || { echo "❌ Missing VLLM_API_KEY"; exit 1; }
[[ -n "${QUAY_ROBOT_NAME:-}" ]] && log "✅ QUAY_ROBOT_NAME is set" || { echo "❌ Missing QUAY_ROBOT_NAME"; exit 1; }
[[ -n "${QUAY_ROBOT_PASSWORD:-}" ]] && log "✅ QUAY_ROBOT_PASSWORD is set" || { echo "❌ Missing QUAY_ROBOT_PASSWORD"; exit 1; }
if [[ "$RHOAI_PIPELINE_PHASE" != "bootstrap" ]]; then
  [[ -n "${OPENAI_API_KEY:-}" ]] && log "✅ OPENAI_API_KEY is set" || { echo "❌ Missing OPENAI_API_KEY"; exit 1; }
fi

if [[ "$RHOAI_PIPELINE_PHASE" == "e2e" ]]; then
  [[ -n "${VLLM_URL:-}" ]] || { echo "❌ e2e phase requires VLLM_URL"; exit 1; }
fi

if [ "$QUIET" != "1" ]; then
  ls -A || true
  oc version
  oc whoami
fi

#========================================
# 2. IN-CLUSTER vLLM (skip when VLLM_URL preset or e2e-only phase)
#========================================
if [[ "$RHOAI_PIPELINE_PHASE" != "e2e" && -z "${VLLM_URL:-}" ]]; then
  log "===== Bootstrapping RHOAI operators ====="
  oc apply -f "$PIPELINE_DIR/manifests/namespaces/nfd.yaml"
  oc apply -f "$PIPELINE_DIR/manifests/namespaces/nvidia-operator.yaml"
  "$PIPELINE_DIR/scripts/bootstrap.sh" "$PIPELINE_DIR"

  log "===== Creating namespace and vLLM secrets ====="
  oc get ns "$NAMESPACE" >/dev/null 2>&1 || oc create namespace "$NAMESPACE"

  create_secret() {
    local name=$1
    shift
    log "Creating/updating secret $name..."
    oc create secret generic "$name" "$@" -n "$NAMESPACE" --dry-run=client -o yaml | oc apply -f -
  }

  create_secret hf-token-secret --from-literal=token="$HUGGING_FACE_HUB_TOKEN"
  create_secret vllm-api-key-secret --from-literal=key="$VLLM_API_KEY"
  create_secret vllm-model-secret --from-literal=key="$MODEL_NAME"

  log "===== vLLM chat template ConfigMap ====="
  curl -sL -o tool_chat_template_llama3.1_json.jinja \
    https://raw.githubusercontent.com/vllm-project/vllm/main/examples/tool_chat_template_llama3.1_json.jinja \
    || { echo "❌ Failed to download jinja template"; exit 1; }
  oc create configmap vllm-chat-template -n "$NAMESPACE" \
    --from-file=tool_chat_template_llama3.1_json.jinja \
    --dry-run=client -o yaml | oc apply -f -

  log "===== Deploying vLLM (GPU) ====="
  "$PIPELINE_DIR/scripts/gpu-setup.sh" "$PIPELINE_DIR"
  # shellcheck source=/dev/null
  source "$PIPELINE_DIR/scripts/fetch-vllm-image.sh"
  "$PIPELINE_DIR/scripts/deploy-vllm.sh" "$PIPELINE_DIR"
  # shellcheck source=/dev/null
  source "$PIPELINE_DIR/scripts/get-vllm-pod-info.sh"
  get_vllm_pod_info
  export VLLM_URL="${KSVC_URL}"
  log "✅ vLLM endpoint: $VLLM_URL"
  create_secret vllm-url-secret --from-literal=key="$VLLM_URL"

  log "===== Smoke-testing vLLM ====="
  oc wait --for=condition=Ready "pod/$POD_NAME" -n "$NAMESPACE" --timeout=600s
  start_time=$(date +%s)
  timeout=200
  while true; do
    if ! oc get pod vllm-test-curl -n "$NAMESPACE" &>/dev/null; then
      oc run vllm-test-curl --image=curlimages/curl:latest \
        --restart=Never -n "$NAMESPACE" -- sleep 3600
      oc wait --for=condition=Ready pod/vllm-test-curl -n "$NAMESPACE" --timeout=60s
    fi
    response=$(oc exec vllm-test-curl -n "$NAMESPACE" -- \
      curl -sk -w '\n%{http_code}' \
      -H 'Content-Type: application/json' \
      -H "Authorization: Bearer $VLLM_API_KEY" \
      -d "{\"model\": \"$MODEL_NAME\", \"prompt\": \"ping\", \"max_new_tokens\": 8}" \
      "$KSVC_URL/v1/completions" 2>&1 || echo -e "\n000")
    http_code=$(echo "$response" | tail -1 | tr -d '[:space:]')
    body=$(echo "$response" | sed '$d')
    if [[ "$http_code" == "200" && "$body" == *text_completion* ]]; then
      log "✅ vLLM API smoke test passed"
      break
    fi
    if (( $(date +%s) - start_time >= timeout )); then
      echo "❌ vLLM API smoke test timed out after ${timeout}s"
      oc delete pod vllm-test-curl -n "$NAMESPACE" --ignore-not-found=true
      exit 1
    fi
    sleep 20
  done
  oc delete pod vllm-test-curl -n "$NAMESPACE" --ignore-not-found=true
else
  if [[ "$RHOAI_PIPELINE_PHASE" != "e2e" ]]; then
    log "✅ Using preset VLLM_URL=$VLLM_URL (skipping operator/vLLM bootstrap)"
  fi
fi

_write_vllm_tekton_results() {
  [[ -n "${VLLM_URL:-}" ]] || { echo "❌ VLLM_URL is not set"; exit 1; }
  [[ -n "${VLLM_URL_FILE:-}" ]] && echo -n "$VLLM_URL" >"$VLLM_URL_FILE"
  [[ -n "${VLLM_API_KEY_FILE:-}" ]] && echo -n "$VLLM_API_KEY" >"$VLLM_API_KEY_FILE"
}

_run_konflux_e2e() {
  [[ -n "${VLLM_URL:-}" ]] || {
    echo "❌ VLLM_URL is not set; in-cluster bootstrap must finish or you must export VLLM_URL"
    exit 1
  }
  export VLLM_URL VLLM_API_KEY VLLM_MODEL
  export LLAMA_STACK_CONFIG="${LLAMA_STACK_CONFIG:-$REPO_ROOT/tests/e2e/configs/run-rhoai.yaml}"
  export LCS_CONFIG="${LCS_CONFIG:-$REPO_ROOT/tests/e2e/configuration/library-mode/lightspeed-stack-rhoai.yaml}"
  export LIGHTSPEED_STACK_IMAGE="${LIGHTSPEED_STACK_IMAGE:-quay.io/lightspeed-core/lightspeed-stack:dev-latest}"
  log "===== Library-mode E2E (pipeline-konflux.sh) ====="
  log "  LLAMA_STACK_CONFIG=$LLAMA_STACK_CONFIG"
  log "  LCS_CONFIG=$LCS_CONFIG"
  log "  VLLM_URL=$VLLM_URL"
  exec "$PIPELINE_DIR/pipeline-konflux.sh"
}

case "$RHOAI_PIPELINE_PHASE" in
  bootstrap)
    _write_vllm_tekton_results
    log "✅ RHOAI bootstrap complete (VLLM_URL=$VLLM_URL)"
    exit 0
    ;;
  e2e)
    _run_konflux_e2e
    ;;
  all|*)
    [[ -n "${VLLM_URL_FILE:-}" ]] && _write_vllm_tekton_results
    _run_konflux_e2e
    ;;
esac