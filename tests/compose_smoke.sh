#!/usr/bin/env bash
# Run only on a disposable local/CI Docker host.
set -euo pipefail
cleanup() { docker compose down -v; }
trap cleanup EXIT
docker compose config -q
docker compose up -d --build
wait_url() {
  for i in $(seq 1 60); do
    if curl -fsS "$1" >/dev/null; then return; fi
    sleep 2
  done
  docker compose ps
  docker compose logs --tail=50
  return 1
}
wait_url http://127.0.0.1:8000/health
wait_url http://127.0.0.1:9090/-/ready
wait_url http://127.0.0.1:3000/api/health
docker compose exec -T redis redis-cli ping | grep -qx PONG
curl -fsS -X POST http://127.0.0.1:8000/demo -H 'Content-Type: application/json' -d '{"scenario":"provider_outage"}' > compose-demo.json
python -c 'import json; d=json.load(open("compose-demo.json")); assert d["requests"][0]["provider"]=="demo-backup"'
curl -fsS http://127.0.0.1:8000/metrics | grep 'llm_gateway_attempts_total.*demo-backup'
for i in $(seq 1 20); do
  if curl -fsSG http://127.0.0.1:9090/api/v1/query --data-urlencode 'query=llm_gateway_attempts_total' > metrics-result.json && python -c 'import json; d=json.load(open("metrics-result.json")); assert any(x["metric"].get("provider")=="demo-backup" for x in d["data"]["result"])'; then
    exit 0
  fi
  sleep 3
done
echo "Prometheus did not scrape the demo metric" >&2
exit 1
