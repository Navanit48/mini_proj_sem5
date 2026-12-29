#!/usr/bin/env bash
# Replace a single local Compose replica and revert its image if health checks fail.
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in api1|api2) service=$1;; *) echo 'Pass api1 or api2'; exit 2;; esac
dc=(docker compose --env-file ../backend/.env -f compose.yaml)
id=$("${dc[@]}" ps -q "$service")
test -n "$id"
test "$(docker inspect -f '{{.State.Health.Status}}' "$id")" = healthy
old=$(docker inspect -f '{{.Image}}' "$id")
tag=$(docker inspect -f '{{.Config.Image}}' "$id")
docker image tag "$old" "aidflow-rollback:$service"
"${dc[@]}" build "$service"
up() { "${dc[@]}" up -d --no-deps --no-build --wait --wait-timeout 100 "$service"; }
if ! up; then
  docker image tag "$old" "$tag"
  up
  echo "Reverted $service after failed health check" >&2
  exit 1
fi
