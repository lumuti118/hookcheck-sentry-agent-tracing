# HookCheck — Sentry Agent Tracing Challenge entry

A tiny daily-Shorts planning agent (Python stdlib only, $0, no API key)
instrumented with Sentry Agent Tracing manual `gen_ai` spans.
Buggy vs fixed: **8,444 → 236 tokens (97.2% fewer), 4 → 1 model calls,
4 → 0 tool errors, 671 ms → 18 ms** (local run, see `evidence-run.txt`).

Honest scope: the model is a deterministic local simulation
(`hookcheck-local-sim-1`), disclosed in `article.md`. Tools, duplicate
check, token accounting from real prompt text, latency, and spans are real.

## Run

```bash
python3 agent.py --mode both          # local span export to traces/
python3 -m unittest -v                # 6 stdlib tests (+1 SDK capture, skips without SDK)
```

## Send traces to Sentry (free Developer plan, no card per challenge FAQ)

```bash
pip install sentry-sdk==3.1.0
SENTRY_DSN=<your-dsn> python3 agent.py --mode both
```

DSN from environment only, never hardcoded/printed. Then check
Sentry → Explore → Agents / Conversations for `hookcheck-buggy-…`
and `hookcheck-fixed-…`.

Verify the SDK path with no account:

```bash
python3 -m unittest test_sentry_capture -v   # local HTTP capture of real SDK envelope
```

## Files

- `agent.py` — agent + manual Sentry `gen_ai` instrumentation + local exporter
- `test_agent.py`, `test_sentry_capture.py` — tests
- `article.md` — DEV submission draft (template sections, tags `devchallenge, sentrychallenge`)
- `demo.html` — recorded-run replay demo
- `sentry-traces-1.png` — Sentry Explore Traces screenshot (15 spans)
- `traces/trace-buggy.json`, `traces/trace-fixed.json` — local span evidence
- `evidence-run.txt` — terminal output of the recorded run
