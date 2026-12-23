# Smart LLM Gateway

![Gateway verification](https://github.com/MyGitmyth/smart-llm-gateway/actions/workflows/ci.yml/badge.svg)

A reliability-focused Python/FastAPI gateway with ordered model-provider failover, atomic daily per-team token/estimated-cost reservations, Redis token-bucket rate limits, an in-process circuit breaker, and privacy-conscious traces. The interactive fault lab runs synthetic scenarios without API keys; the local API can call a real Ollama model, OpenAI or Anthropic via explicit operator configuration.

**[Try the interactive demo](https://mygitmyth.github.io/MyGitmyth/demos/gateway/)** · [Releases and installation artifacts](https://github.com/MyGitmyth/smart-llm-gateway/releases) · [Contributing](CONTRIBUTING.md)

![Actual reliability lab showing injected primary failures and fallback](docs/demo.jpg)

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

### Use an OpenAI-style client (limited text subset)

After configuring a team token and starting the local gateway in real-provider mode as shown above:

```python
# pip install openai
import os
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8088/v1",
    api_key=os.environ["GATEWAY_TEAM_TOKEN"],  # your configured team token
    max_retries=0,  # gateway already implements bounded retries
)
result = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Explain failover in one sentence."}],
    max_completion_tokens=64,
)
print(result.choices[0].message.content)
```

The authenticated `GET /v1/models` lists `auto`, an operator-managed logical model. The gateway preserves a bounded text conversation with an optional leading system message, user/assistant history and final user message (up to 32 messages and 4,000 characters total). It reports provider-measured usage, the selected model, and response headers `X-Gateway-Provider` and `X-Gateway-Trace-Id`. Either token-limit field is supported, not both. Requests with streaming, tools, images, sampling parameters or unknown fields fail explicitly. JSON-object mode is provider-dependent: callers must validate output themselves. The native `/v1/complete` route remains available.

### Smoke-test the local endpoint with curl

Set `GATEWAY_TEAM_TOKEN` to the same team token configured on your local gateway. This
example uses a fictional prompt and requires no SDK:

```bash
curl -sS -i --max-time 10 http://127.0.0.1:8088/v1/chat/completions \
  -H "Authorization: Bearer ${GATEWAY_TEAM_TOKEN:?set your local team token}" \
  -H 'Content-Type: application/json' \
  --data '{"model":"auto","messages":[{"role":"user","content":"Describe a spare battery in one sentence."}],"max_completion_tokens":32}'

curl -sS -i --max-time 10 http://127.0.0.1:8088/v1/chat/completions \
  -H "Authorization: Bearer ${GATEWAY_TEAM_TOKEN:?set your local team token}" \
  -H 'Content-Type: application/json' \
  --data '{"model":"auto","messages":[{"role":"user","content":"Describe a spare battery in one sentence."}],"stream":true}'
```

Look for HTTP 200 on the first request, with `X-Gateway-Provider` and `X-Gateway-Trace-Id`
in the headers and `usage` in the JSON body. Values vary with the provider. The second
request returns HTTP 400 with `error.code` set to `unsupported_or_invalid_chat_request`,
because streaming is unsupported.

### Paid cloud providers (optional, not exercised in CI)

Set `ALLOW_PAID_PROVIDERS=1`, choose the ordered list in `GATEWAY_PROVIDER_ORDER` (e.g. `openai,anthropic,ollama`), and configure each selected cloud provider's `OPENAI_MODEL` / `ANTHROPIC_MODEL`, API key environment variable, and positive `*_INPUT_MICROUSD_PER_TOKEN` / `*_OUTPUT_MICROUSD_PER_TOKEN` integer rates based on your account's current pricing. Set an explicit nonzero daily USD-micro-unit allowance in the relevant team policy. Cloud use may incur real charges and transmit prompts to providers; enable only when authorized. No secrets belong in this repository.

### Monitoring

```bash
docker compose up --build
```

The isolated local demo stack includes the gateway, Redis, Prometheus at localhost:9090 and Grafana at localhost:3000. The provisioning files contain a Prometheus datasource and a gateway dashboard. The Grafana development password is defined in the Compose file; do not use the stack as an internet-facing deployment. Running synthetic scenarios increments the process's `demo-*` metrics. Real provider use is performed in a separately configured local server. `ENABLE_OTEL=1` exports provider-attempt metadata spans to the console; no prompt/key is attached. The CI Compose job checks actual container startup, a synthetic fallback scenario, Redis, Grafana health and Prometheus scraping; inspect the current workflow result before relying on the stack.

For a containerized local model, export your own team configuration (as above), then:

```bash
docker compose --profile local-model up -d --build
docker compose exec ollama ollama pull qwen3:0.6b
```

In this setup use the gateway at port 8000. The default Compose stack is a synthetic lab with no configured team credentials; the optional Ollama profile downloads a real model. Persistent volumes hold the model and local usage ledger. The Ollama endpoint is operator-controlled and restricted to loopback or the named Compose service.

## Engineering decisions

- Atomic reservations before every provider attempt prevent concurrent oversubscription of the *estimated* allowance. Reconcile measured tokens and configured price rates on success; retain reservations for uncertain usage and interrupted calls. Failed requests with an explicit nonbillable rejection settle to zero.
- Input reservations use UTF-8 bytes plus overhead, not the model's exact tokenizer. Prices are operator estimates, not invoice reconciliation; actual usage may exceed estimates. Use provider-side billing controls for real financial caps.
- Retriable HTTP 429/408/5xx and network errors use bounded retries, then an explicitly configured fallback; nontransient requests stop. Ambiguous provider timeouts may incur charges even after a fallback. Unknown usage is conservatively accounted.
- An atomic Redis Lua token bucket shares rate limiting across workers. Redis failures fail closed. Default memory bucket and circuit state are process-local.
- Traces contain provider, outcome and latency only; no user prompt or key. Metrics are aggregate and must be secured in deployments. SQLite is a prototype transactional budget ledger, not a distributed billing service.
- Fixed endpoints, no redirects, bounded prompt/output, explicit cloud opt-in, authenticated team budget lookups, and no caller-selected provider URLs.

## Reproducible benchmark

```bash
python evaluation/benchmark.py --requests 200
```

The benchmark measures sequential gateway overhead with real SQLite reservations, synthetic adapters, and no model/network/Redis/retry-delay time. In one local Linux/Python 3.12 run (200 requests per case), healthy p50/p95 were 0.360/2.326 ms and one-failure-then-backup p50/p95 were 0.714/2.760 ms, with 200 and 400 total attempts respectively. These numbers are environment-specific, not live model latency or production throughput. See [raw local results](evaluation/benchmark-local.json) and CI-generated benchmark artifacts.

## Install a release

[GitHub Releases](https://github.com/MyGitmyth/smart-llm-gateway/releases) contains the versioned wheel/source archive once the verification pipeline passes. Download the wheel and install with `python -m pip install './smart_llm_gateway-0.2.0-py3-none-any.whl[api]'`. This package has not been published to PyPI.

## Verification

```bash
python -m unittest discover -s tests -p 'test_*.py' -v
```

Tests cover fallback, circuit open/half-open, budget protection, concurrent ledger reservation, tenant isolation, limiter refill, authenticated API and provider request contracts. The GitHub Actions workflow also executes actual Chromium browser scenarios and a separate integration with a real Redis service, a real Ollama model after injected primary failures, and actual OpenTelemetry span export. Inspect the run artifact for measured results. Cloud adapter contracts are tested locally with substitutes; no real paid key is configured.

## Limitations

Not a managed production LLM service. No streaming, tool calling, multimodal inputs, provider-specific tokenizer, distributed circuit state, request idempotency, SSO or durable external telemetry collector. The demo uses synthetic fault adapters, not paid services. The service should run behind an authenticated TLS gateway with secure secret management and production monitoring before exposing it externally.


## Observed live integration

The browser lab shows two injected primary failures and a successful synthetic fallback.

**Observed integration:** the first CI run admitted 5 of 30 concurrent Redis requests, isolated a second team, completed an actual Ollama call after two injected failures (`READY.`), recorded 22 input and 3 output tokens, and exported three OpenTelemetry spans. Two ambiguous attempts remained reserved. [Run evidence](https://github.com/MyGitmyth/smart-llm-gateway/actions/runs/51247978540).

If this tool helps your experiments, a GitHub star or a reproducible issue is welcome.
