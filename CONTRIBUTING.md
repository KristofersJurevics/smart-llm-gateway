# Contributing

Thank you for trying the gateway. Small, well-tested improvements are welcome.

1. Describe a reproducible problem or improvement in an issue; do not include real prompts, provider keys, team tokens, or confidential data.
2. Fork the repository and create a focused branch. Use Python 3.10+.
3. Install development dependencies: `python -m pip install -e '.[api,redis,telemetry]' openai`.
4. Run `python -m unittest discover -s tests -p 'test_*.py' -v` and add regression tests for changes.
5. Run `python evaluation/benchmark.py` if changing routing/accounting; compare on the same machine and distinguish synthetic overhead from provider latency.
6. Open a pull request describing the change, testing evidence, and known limitations.

Use fake credentials and synthetic prompts in tests. No paid service is required for ordinary contributions. Report security issues privately using SECURITY.md.
