# Smart LLM Gateway

![Gateway verification](https://github.com/MyGitmyth/smart-llm-gateway/actions/workflows/ci.yml/badge.svg)

A reliability-focused Python/FastAPI gateway with ordered model-provider failover, atomic daily per-team token/estimated-cost reservations, Redis token-bucket rate limits, an in-process circuit breaker, and privacy-conscious traces. The interactive fault lab runs synthetic scenarios without API keys; the local API can call a real Ollama model, OpenAI or Anthropic via explicit operator configuration.

## Architecture

```mermaid
flowchart LR
    A[Authorized team request] --> B[Token bucket]
    B --> C[Route policy and circuit breaker]
    C --> D[SQLite atomic usage reservation]
    D --> E{Provider}
    E --> O[Ollama]
    E --> P[OpenAI opt-in]
    E --> N[Anthropic opt-in]
    E -->|Transient error| C
    E -->|Response| F[Settle usage]
    F --> G[Normalized completion and trace]
    C --> M[Prometheus metrics]
    E --> T[OpenTelemetry spans]
```

## Try the [live reliability lab](https://mygitmyth.github.io/MyGitmyth/demos/gateway/)

The public demo runs the same synthetic scenarios in a browser Python runtime; no server, API key or model download is required. [CI screenshot and integration results](https://github.com/MyGitmyth/smart-llm-gateway/actions/runs/51247978540) are published as run artifacts.

## Run the reliability lab locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[api]'
uvicorn llm_gateway.api:app --host 127.0.0.1 --port 8088
```

After the server starts, open http://127.0.0.1:8088/ on the same computer. Select a scenario: primary outage, healthy routing, team isolation, rate limits, daily budget exhaustion or circuit breaker. Every outcome is calculated by the same gateway/ledger code using clearly labeled synthetic adapters. The API docs are at the local `/docs` endpoint.

## Real local provider mode

Run Ollama separately, pull `qwen3:0.6b`, and configure a distinct bearer token for each fictional team. Generate your own random token; the placeholder below is intentionally not a secret.

```bash
ollama pull qwen3:0.6b
export GATEWAY_TEAMS_JSON='{"engineering":{"token":"replace-with-a-random-token-at-least-24-chars","daily_tokens":20000,"daily_cost_microusd":0}}'
export GATEWAY_PROVIDER_ORDER=ollama
export OLLAMA_MODEL=qwen3:0.6b
uvicorn llm_gateway.api:app --host 127.0.0.1 --port 8088
```

POST a prompt to `/v1/complete` (optional `json_mode: true` requests JSON-object mode from Ollama and OpenAI; Anthropic is prompt-only, and consumers must validate output) using `Authorization: Bearer <team token>`. Use `GET /v1/usage` with the same credential to inspect the team's UTC-day usage and policy. Real provider mode has no synthetic success fallback. Provider URLs are fixed; model names and credentials are server-side only. No free cloud calls are implied.

### Paid cloud providers (optional, not exercised in CI)

Set `ALLOW_PAID_PROVIDERS=1`, choose the ordered list in `GATEWAY_PROVIDER_ORDER` (e.g. `openai,anthropic,ollama`), and configure each selected cloud provider's `OPENAI_MODEL` / `ANTHROPIC_MODEL`, API key environment variable, and positive `*_INPUT_MICROUSD_PER_TOKEN` / `*_OUTPUT_MICROUSD_PER_TOKEN` integer rates based on your account's current pricing. Set an explicit nonzero daily USD-micro-unit allowance in the relevant team policy. Cloud use may incur real charges and transmit prompts to providers; enable only when authorized. No secrets belong in this repository.

### Monitoring

```bash
docker compose up --build
```

The isolated local demo stack includes the gateway, Redis, Prometheus at localhost:9090 and Grafana at localhost:3000. The provisioning files contain a Prometheus datasource and a gateway dashboard. The Grafana development password is defined in the Compose file; do not use the stack as an internet-facing deployment. Running synthetic scenarios increments the process's `demo-*` metrics. Real provider use is performed in a separately configured local server. `ENABLE_OTEL=1` exports provider-attempt metadata spans to the console; no prompt/key is attached. The Docker stack itself has not yet been independently verified.

## Engineering decisions

- Atomic reservations before every provider attempt prevent concurrent oversubscription of the *estimated* allowance. Reconcile measured tokens and configured price rates on success; retain reservations for uncertain usage and interrupted calls. Failed requests with an explicit nonbillable rejection settle to zero.
- Input reservations use UTF-8 bytes plus overhead, not the model's exact tokenizer. Prices are operator estimates, not invoice reconciliation; actual usage may exceed estimates. Use provider-side billing controls for real financial caps.
- Retriable HTTP 429/408/5xx and network errors use bounded retries, then an explicitly configured fallback; nontransient requests stop. Ambiguous provider timeouts may incur charges even after a fallback. Unknown usage is conservatively accounted.
- An atomic Redis Lua token bucket shares rate limiting across workers. Redis failures fail closed. Default memory bucket and circuit state are process-local.
- Traces contain provider, outcome and latency only; no user prompt or key. Metrics are aggregate and must be secured in deployments. SQLite is a prototype transactional budget ledger, not a distributed billing service.
- Fixed endpoints, no redirects, bounded prompt/output, explicit cloud opt-in, authenticated team budget lookups, and no caller-selected provider URLs.

## Verification

```bash
python -m unittest discover -s tests -p 'test_*.py' -v
```

Tests cover fallback, circuit open/half-open, budget protection, concurrent ledger reservation, tenant isolation, limiter refill, authenticated API and provider request contracts. The GitHub Actions workflow also executes actual Chromium browser scenarios and a separate integration with a real Redis service, a real Ollama model after injected primary failures, and actual OpenTelemetry span export. Inspect the run artifact for measured results. Cloud adapter contracts are tested locally with substitutes; no real paid key is configured.

## Limitations

Not a managed production LLM service. No streaming, multi-turn chat, provider-specific tokenizer, distributed circuit state, request idempotency, SSO or durable external telemetry collector. The demo uses synthetic fault adapters, not paid services. The service should run behind an authenticated TLS gateway with secure secret management and production monitoring before exposing it externally.


## Live failover screenshot

![Live failover screenshot](docs/demo.jpg)

The browser lab shows two injected primary failures and a successful synthetic fallback.

**Observed integration:** the first CI run admitted 5 of 30 concurrent Redis requests, isolated a second team, completed an actual Ollama call after two injected failures (`READY.`), recorded 22 input and 3 output tokens, and exported three OpenTelemetry spans. Two ambiguous attempts remained reserved. [Run evidence](https://github.com/MyGitmyth/smart-llm-gateway/actions/runs/51247978540).
