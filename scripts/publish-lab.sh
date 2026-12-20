#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(az account show --query id -o tsv) == f1c89731-86b0-4cd4-bd2d-f2347c1d62d2 ]] || { echo "Wrong subscription" >&2; exit 1; }
registry=acrbooks8520acaa4d
server=$(az acr show -g rg-migration-dev -n "$registry" --query loginServer -o tsv)
tag="${1:?Supply a unique build ID}"
[[ "$tag" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]] || exit 1
az acr login --name "$registry"
image="$server/bookshelf-api:$tag"
docker build --platform linux/amd64 -t "$image" .
docker push "$image"
digest=$(az acr repository show -n "$registry" --image "bookshelf-api:$tag" --query digest -o tsv)
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] || exit 1
echo "Terraform image_digest = \"$digest\""
echo "##vso[task.setvariable variable=image;isOutput=true]$server/bookshelf-api@$digest"
