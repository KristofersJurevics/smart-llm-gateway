## v0.2.0 — local-first LLM reliability gateway

- Try the [no-key interactive reliability lab](https://mygitmyth.github.io/MyGitmyth/demos/gateway/).
- Use a limited OpenAI-style non-streaming text chat API with the logical model `auto`. Provider selection is controlled by the operator, not clients.
- Preserve multi-turn roles through bounded provider retries and route fallback, with per-team estimated token/cost reservations.
- Try the Compose development stack, monitor synthetic fault scenarios in Prometheus/Grafana, and inspect reproducible benchmark output.
- Download the Python wheel or source distribution below. The package is **not published on PyPI**. The release also includes a recording of the actual browser fault lab and measured synthetic benchmark JSON.

The demo is synthetic. Local Ollama integration is tested separately; paid OpenAI/Anthropic adapter contracts are tested with substitutes, not live paid credentials. No streaming, tools, multimodal requests or production security guarantee.
