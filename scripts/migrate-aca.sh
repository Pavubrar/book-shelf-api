#!/usr/bin/env bash
set -euo pipefail
job=(--name job-migration --resource-group rg-migration-dev)
image=${1:?Missing build image}
[[ $image =~ ^acrbooks8520acaa4d\.azurecr\.io/bookshelf-api@sha256:[0-9a-f]{64}$ ]] || exit 1
# Start overrides replace the job template. Project the job onto the execution API schema.
umask 077
body=$(mktemp)
trap 'rm -f "$body"' EXIT
id=$(az containerapp job show "${job[@]}" --query id -o tsv)
[[ $id == /subscriptions/f1c89731-86b0-4cd4-bd2d-f2347c1d62d2/* ]] || exit 1
az containerapp job show "${job[@]}" --query properties.template -o json |
  python3 -c '
import json, sys
template = json.load(sys.stdin)
containers = template["containers"]
if len(containers) != 1 or containers[0]["name"] != "job":
    sys.exit("Unexpected migration container")
container = containers[0]
env = {item["name"]: item.get("value") or item.get("secretRef") for item in container.get("env", [])}
if env.get("RunMigrations") != "true" or not all(env.get(k) for k in ("ConnectionStrings__DefaultConnection", "AZURE_CLIENT_ID")):
    sys.exit("Migration configuration missing or disabled")
# This lab supports a single migration container with no volume or init dependencies.
if template.get("volumes") or template.get("initContainers") or container.get("volumeMounts"):
    sys.exit("Review migration job dependencies before overriding its template")
execution = {k: container[k] for k in ("name", "args", "command") if container.get(k) is not None}
execution["image"] = sys.argv[1]
execution["resources"] = {k: container["resources"][k] for k in ("cpu", "memory")}
execution["env"] = [{k: v for k, v in item.items() if k in ("name", "value", "secretRef") and v is not None}
                    for item in container["env"]]
json.dump({"containers": [execution]}, sys.stdout)
' "$image" > "$body"
execution=$(az rest --method post --url "https://management.azure.com$id/start?api-version=2025-01-01" \
  --headers Content-Type=application/json --body "@$body" --query name -o tsv)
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
