#!/usr/bin/env bash
# Sourceable diagnostics for lightspeed-stack-service deploy/wait failures.
# Usage: source this file, then call lcs_pod_diagnostics [tail-lines].

lcs_pod_diagnostics() {
  local pod_name="${1:-lightspeed-stack-service}"
  local log_tail="${2:-250}"
  local ns="${NAMESPACE:-e2e-rhoai-dsc}"
  local ctr tmp

  echo "[e2e] ========== diagnostics: pod/${pod_name} (namespace ${ns}) =========="
  oc get pod "$pod_name" -n "$ns" -o wide 2>&1 | while IFS= read -r line || [[ -n "$line" ]]; do
    echo "[e2e] $line"
  done || true

  if ! oc get pod "$pod_name" -n "$ns" &>/dev/null; then
    echo "[e2e] pod not found — recent events in ${ns}:"
    oc get events -n "$ns" --sort-by='.lastTimestamp' 2>&1 | tail -30 | while IFS= read -r line || [[ -n "$line" ]]; do
      echo "[e2e] $line"
    done || true
    return 0
  fi

  while IFS= read -r ctr; do
    [[ -n "$ctr" ]] || continue
    echo "[e2e] ========== oc logs -c ${ctr} (tail ${log_tail}) =========="
    tmp=$(mktemp)
    oc logs "$pod_name" -n "$ns" -c "$ctr" --tail="$log_tail" >"$tmp" 2>&1 || true
    while IFS= read -r line || [[ -n "$line" ]]; do
      echo "[e2e] $line"
    done <"$tmp"
    rm -f "$tmp"
  done < <(
    oc get pod "$pod_name" -n "$ns" -o jsonpath='{range .spec.initContainers[*]}{.name}{"\n"}{end}{range .spec.containers[*]}{.name}{"\n"}{end}' 2>/dev/null \
      || true
  )

  echo "[e2e] ========== oc describe pod/${pod_name} =========="
  oc describe pod "$pod_name" -n "$ns" 2>&1 | while IFS= read -r line || [[ -n "$line" ]]; do
    echo "[e2e] $line"
  done || true

  echo "[e2e] ========== recent events for pod/${pod_name} =========="
  oc get events -n "$ns" --sort-by='.lastTimestamp' 2>&1 \
    | grep -F "$pod_name" | tail -25 | while IFS= read -r line || [[ -n "$line" ]]; do
    echo "[e2e] $line"
  done || true
}