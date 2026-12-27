---
title: My Shorts agent read its whole 180-episode archive 4 times, invented a publish button, and still picked a repeat
published: false
tags: devchallenge, sentrychallenge
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I Built

I post five short folk-tale videos a day from a phone with almost no storage left. The hard part is not making one video. It is not repeating yourself on day 40.

So I built **HookCheck**, a small agent that plans tomorrow's hook. It has one job: suggest a fresh title, check it against the archive of past episodes, check the title fits a Short, and pick the next posting slot.

Then I traced it, and the trace showed the agent doing the exact opposite of its job. In the first version it:

- read the full 180-episode archive on every single model call,
- invented a `publish_video` tool that does not exist, four times in a row,
- and after all that, suggested episode 1 again.

The fixed version does the same job in **1 model call instead of 4, with 97.2% fewer tokens (8,444 → 236), zero tool errors, and about 37× lower wall time (671 ms → 18 ms)** in my local run. Same task, same archive. The only thing that changed is what the traces forced me to fix.

One honest disclosure before the numbers: to keep this runnable by anyone at $0 with no API key, the model is a deterministic local simulation (`hookcheck-local-sim-1`). What is not simulated: the tool calls, the duplicate check against the 180-title archive, the token accounting (estimated from the actual prompt text at ~4 chars/token, so stuffing the archive in really does cost more), the measured latency, and every Sentry span. The instrumentation is the point, and it carries over unchanged to a live model: swap `simulate_model()` for a real client and read its usage metadata instead of estimating.

AI disclosure: I directed this build with an AI coding assistant, which the challenge explicitly allows. The agent design, the archive, and the fixes are mine to explain below.

## Demo

Demo replay: [demo.html in the repo](https://github.com/lumuti118/hookcheck-sentry-agent-tracing/blob/main/demo.html) — open it locally after cloning, or run `python3 agent.py --mode both` for the live terminal version.

The demo replays the recorded `--mode both` run: the buggy agent burning 8,444 tokens and erroring on an invented tool four times, then the fixed agent finishing in one call.

## Code

Public repo: https://github.com/lumuti118/hookcheck-sentry-agent-tracing

Run it yourself, no keys, no install:

```bash
python3 agent.py --mode both
python3 -m unittest -v
```

To send the same spans to your own Sentry project (the free Developer plan includes Agent Tracing):

```bash
pip install sentry-sdk==3.1.0
SENTRY_DSN=<your-dsn> python3 agent.py --mode both
```

The DSN is read from the environment only. It is never hardcoded and never printed.

## How I Traced My Agent with Sentry

The loop is hand-written, so there is no framework integration to auto-instrument. I used manual instrumentation with the Python SDK (`sentry-sdk` 3.1.0), following the `gen_ai` span conventions. Every run is one span tree:

```
invoke_agent HookCheck            gen_ai.invoke_agent
├── chat hookcheck-local-sim-1    gen_ai.chat
├── execute_tool check_duplicate  gen_ai.execute_tool
├── execute_tool check_title_length
└── execute_tool next_slot
```

Three span types carry everything:

- **`gen_ai.invoke_agent`** (root): agent name, conversation id, mode, archive size, and my own counters — model calls, tool calls, tool errors, total tokens — so a run summary is visible without opening every child.
- **`gen_ai.chat`**: `gen_ai.provider.name`, `gen_ai.request.model`, attempt number, prompt size in characters, `gen_ai.usage.input_tokens` / `output_tokens` / `total_tokens`, finish reason, and the output message.
- **`gen_ai.execute_tool`**: `gen_ai.tool.name`, the call arguments, and the result. A failed call gets `status=error` and `error.type=UnknownTool`.

Two setup details mattered:

- `traces_sample_rate=1.0` and `data_collection={"gen_ai": {"record_inputs": True, "record_outputs": True}}`, so the AI Agents views actually show messages and token usage.
- `sentry_sdk.ai.set_conversation_id(...)` per run (`hookcheck-buggy-aa29f7d6` / `hookcheck-fixed-cb0aa41e`) plus `sentry_sdk.new_trace()`, so the before and after runs land as separate conversations I can diff in **Explore → Agents / Conversations**.

In SDK 3.x the operation goes in the `sentry.op` attribute; there is no `op=` argument anymore. That cost me one confused half hour.

The same code also records the span tree locally (`traces/trace-buggy.json`, `traces/trace-fixed.json`), so the demo works with no DSN at all. Setting `SENTRY_DSN` sends the identical spans to Sentry. I verified the SDK path without an account first: `test_sentry_capture.py` points a throwaway DSN at a local HTTP capture server and asserts the real SDK emits `gen_ai.invoke_agent`, `gen_ai.chat`, and `gen_ai.execute_tool` spans with token usage. That test passing is how I knew the instrumentation was right before I ever opened the Sentry UI.

## What the Traces Showed

### 1. How the agent performs

| Run | Model calls | Tool calls | Tool errors | Tokens (in/out) | Wall time | Cost |
|---|---|---|---|---|---|---|
| Buggy | 4 | 5 | 4 | 8,444 (8,372 / 72) | 671 ms | $0.00 local |
| Fixed | 1 | 3 | 0 | 236 (220 / 16) | 18 ms | $0.00 local |

The cost column is $0 because the model is local. The token column is the one that would hurt with a paid model, and it is also the column I could not see before tracing. My stdout log said "suggested a hook". The trace said "read 8,372 characters of archive four times to do it".

### 2. What went wrong

Three separate bugs, all visible in one trace tree:

**Bug 1: the archive was in every prompt.** The buggy prompt was 8,372 characters because I pasted all 180 past titles in "so it won't repeat itself". Each `chat` span showed ~2,093 input tokens. The agent did not need the archive in context. It needed a lookup.

**Bug 2: an invented tool, retried blindly.** The model kept requesting `publish_video`. There is no such tool — publishing is a human tap on my phone. Each attempt produced a red `execute_tool publish_video` span with `error.type=UnknownTool`, and my loop just retried, re-sending the entire archive each time. Four attempts, four identical errors, 8,444 tokens. Without the trace this looked like "the agent is thinking". With the trace it was obviously a loop.

**Bug 3: it repeated episode 1 anyway.** After four attempts the suggestion was literally "Ep.001 Kentongan berbunyi sendiri tengah malam". The duplicate check, when it finally ran, returned all 9 matching Kentongan titles verbosely — more context nobody needed. The archive in the prompt did not prevent the repeat. It caused it: the model anchored on the first title it saw.

### 3. How I fixed it

Each fix maps to one thing the trace showed:

- **Archive out of the prompt, into a tool.** The fixed prompt carries only the last 14 titles (878 characters, 220 tokens). Older episodes are checked by `check_duplicate`, a hash-set theme lookup that returns a count, not a list. Prompt size stopped growing with the archive, which matters when the archive is the thing that grows every day.
- **Tool allowlist validated before execution.** A requested tool that is not in `{check_duplicate, check_title_length, next_slot}` is blocked and counted, never executed. An invented `publish_video` can no longer burn a retry loop. In the fixed run there were zero tool errors.
- **Terse tool results.** `check_duplicate` returns `{theme, match_count}`. The verbose match list was pure token waste flowing back into context.

The fixed trace is boring, which is the point: one `chat` span, three green `execute_tool` spans, a fresh title — "Ep.181 Lonceng Sepeda di Gang Sempit berbunyi tanpa pengendara" — and counters on the root span that match the table above.

## Traces and Screenshots

Verified in Sentry Explore → Traces on 28 Dec 2026: **15 spans** landed from the real `--mode both` run against the HookCheck project — the buggy conversation with its four `chat` spans and four error `execute_tool publish_video` spans, and the fixed conversation with one `chat` span and three successful tool spans.

![Sentry Explore Traces showing 15 HookCheck spans](https://raw.githubusercontent.com/lumuti118/hookcheck-sentry-agent-tracing/main/sentry-traces-1.png)

What to look for in the screenshots: the buggy conversation (`hookcheck-buggy-…`) shows four `chat` spans at ~2,093 input tokens each and four error tool spans; the fixed conversation (`hookcheck-fixed-…`) shows one `chat` span at 220 input tokens and three successful tool spans.

## Bonus

Conversations and wasted tokens, both. The conversation ids made the before/after diff trivial — two rows, same task, wildly different token counts. The wasted-token find was the real prize: 8,208 of the buggy run's 8,444 tokens (97%) bought nothing. They were the archive, re-read four times, in service of a tool that does not exist, ending in a repeat of episode 1.

The lesson I am keeping: if a piece of context only needs to be *checked*, it belongs behind a tool, not in the prompt. And if your agent can invent a tool, your loop must be able to say no before the retry, not after the fourth identical error span.

Thanks for reading. If you run it, `python3 agent.py --mode both` prints the whole story in six lines.
