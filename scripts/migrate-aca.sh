#!/usr/bin/env bash
set -euo pipefail
job=(--name job-migration --resource-group rg-migration-dev)
execution=$(az containerapp job start "${job[@]}" --container-name job --image "${1:?Missing build image}" --query name -o tsv)
[[ -n "$execution" ]] || { echo "Missing migration execution ID" >&2; exit 1; }

for ((attempt=1; attempt<=60; attempt++)); do
  status=$(az containerapp job execution show "${job[@]}" --job-execution-name "$execution" \
    --query properties.status -o tsv)
  echo "Migration $execution: $status"
  case "$status" in
    Succeeded) exit 0 ;;
    Running|Processing|Pending|Starting) sleep 10 ;;
    *) exit 1 ;;
  esac
done
echo "Migration timed out. Check execution $execution before retrying." >&2
exit 1
