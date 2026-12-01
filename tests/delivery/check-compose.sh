#!/usr/bin/env bash
# Run the production demo in a disposable checkout on an isolated Docker engine.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
export COMPOSE_PROJECT_NAME="vector-delivery-$(python3 -c 'import secrets; print(secrets.token_hex(6))')"
compose=(docker compose --profile app --profile demo)

python3 examples/configure.py

cleanup() {
  local result=$?
  trap - EXIT
  if (( result != 0 )); then
    "${compose[@]}" ps --all || true
  fi
  if ! "${compose[@]}" down --volumes; then
    if (( result == 0 )); then
      result=1
    fi
  fi
  exit "$result"
}
trap cleanup EXIT

# Provision the project network and the orders fixture's certificate first.
"${compose[@]}" up -d demo-orders
network_subnet="$(docker network inspect "${COMPOSE_PROJECT_NAME}_default" +  --format '{{(index .IPAM.Config 0).Subnet}}')"
printf 'VRAG_EXTERNAL_DB_CIDRS=%s\n' "$network_subnet" >> backend/.env

"${compose[@]}" config --quiet
"${compose[@]}" up --build --wait --wait-timeout 180

for url in +  'http://127.0.0.1:3080/readyz' +  'http://127.0.0.1:3080/phoenix/healthz' +  'http://127.0.0.1:18990/health'; do
  curl --silent --show-error --fail --max-time 5 --retry 30 +    --retry-delay 2 --retry-all-errors "$url" >/dev/null
done

"${compose[@]}" exec -T api python - --url http://127.0.0.1:8000 < examples/check_orders.py
"${compose[@]}" exec -T demo-sap python - < examples/check_sap_mcp.py
node tests/delivery/check-web.cjs http://127.0.0.1:3080 http://demo-model:18990/v1
