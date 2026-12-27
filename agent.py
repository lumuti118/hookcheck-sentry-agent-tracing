#!/usr/bin/env python3
"""HookCheck: a tiny daily-Shorts planning agent, traced with Sentry Agent Tracing.

Honest scope
------------
The "model" is a deterministic local simulation (`hookcheck-local-sim-1`).
That keeps the demo runnable by anyone at $0 with no API key. What is NOT
simulated: the tool calls, the duplicate check against a real (synthetic)
180-episode archive, token accounting estimated from the actual prompt text
(~4 chars/token, so stuffing the archive into the prompt really does cost
more), the measured latency, and every span.

Tracing
-------
Every run builds one span tree:

    invoke_agent HookCheck            gen_ai.invoke_agent
    |-- chat hookcheck-local-sim-1    gen_ai.chat
    |-- execute_tool check_duplicate  gen_ai.execute_tool
    ...

The same spans are always written locally to traces/trace-<mode>.json.
If SENTRY_DSN is set in the environment and `sentry-sdk` is installed,
the identical spans are also sent to Sentry (free Developer plan is enough).
No DSN is ever hardcoded or printed.

Usage:
    python3 agent.py --mode both
    SENTRY_DSN=... python3 agent.py --mode both   # also sends to Sentry
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sys
import time
from pathlib import Path

try:
    import sentry_sdk
    from sentry_sdk import ai as sentry_ai
except ImportError:  # stdlib-only run: local span export still works
    sentry_sdk = None
    sentry_ai = None

MODEL = "hookcheck-local-sim-1"
PROVIDER = "local"
ALLOWED_TOOLS = {"check_duplicate", "check_title_length", "next_slot"}

# --- Synthetic archive: 180 past episode titles (folk-tale Shorts) ---------
_THEMES = [
    "Kentongan", "Sumur Tua", "Pohon Beringin", "Jembatan Bambu",
    "Pasar Malam", "Lampu Petromak", "Sawah Berkabut", "Gubuk Nelayan",
    "Bukit Kapur", "Sungai Keruh", "Warung Kopi", "Balai Desa",
    "Pohon Mangga", "Atap Seng", "Sumur Bor", "Kandang Kambing",
    "Jalan Setapak", "Musholla Kecil", "Toko Kelontong", "Pintu Gerbang",
]
_HOOKS = [
    "berbunyi sendiri tengah malam", "menyimpan rahasia lama",
    "dijaga sosok tak terlihat", "berubah setelah hujan pertama",
    "membuat warga berhenti lewat", "terdengar dari kejauhan",
    "tak pernah dibuka lagi", "menjadi saksi bisu",
    "ditemukan anak penggembala", "bercerita tanpa kata",
]
ARCHIVE = [
    f"Ep.{i + 1:03d} {_THEMES[i % len(_THEMES)]} {_HOOKS[(i // len(_THEMES)) % len(_HOOKS)]}"
    for i in range(180)
]
TASK = "Plan tomorrow's Short: a fresh folk-tale hook, not a repeat of a past episode."


def estimate_tokens(text: str) -> int:
    """Rough, disclosed estimate: ~4 characters per token."""
    return max(1, (len(text) + 3) // 4)


# --- Span recording (local always, Sentry when DSN present) ----------------
class Tracer:
    def __init__(self, sentry_enabled: bool):
        self.sentry_enabled = sentry_enabled
        self.spans: list[dict] = []
        self._stack: list[dict] = []

    @contextlib.contextmanager
    def span(self, name: str, op: str, attributes: dict):
        record = {
            "name": name,
            "op": op,
            "attributes": dict(attributes),
            "status": "ok",
            "children": [],
        }
        if self._stack:
            self._stack[-1]["children"].append(record)
        else:
            self.spans.append(record)
        self._stack.append(record)
        start = time.perf_counter()
        sentry_cm = contextlib.nullcontext(None)
        if self.sentry_enabled:
            attrs = {"sentry.op": op, **attributes}
            sentry_cm = sentry_sdk.start_span(name=name, attributes=attrs)
        try:
            with sentry_cm as sentry_span:
                yield SpanHandle(record, sentry_span)
        except Exception as exc:
            record["status"] = "error"
            record["attributes"]["error.type"] = type(exc).__name__
            raise
        finally:
            record["duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
            self._stack.pop()


class SpanHandle:
    def __init__(self, record: dict, sentry_span):
        self._record = record
        self._sentry_span = sentry_span

    def set_attribute(self, key, value):
        self._record["attributes"][key] = value
        if self._sentry_span is not None:
            self._sentry_span.set_attribute(key, value)

    def set_error(self, error_type: str):
        self._record["status"] = "error"
        self.set_attribute("error.type", error_type)
        if self._sentry_span is not None:
            try:
                from sentry_sdk.traces import SpanStatus
                self._sentry_span.status = SpanStatus.ERROR
            except Exception:
                pass


# --- Real tools -------------------------------------------------------------
def check_duplicate(title: str, verbose: bool = False) -> dict:
    """Exact-theme duplicate check against the archive (hash set, O(1) themes)."""
    theme = next((t for t in _THEMES if t.lower() in title.lower()), None)
    matches = [t for t in ARCHIVE if theme and theme.lower() in t.lower()]
    if verbose:  # v1 mistake: return every match, it all goes back into context
        return {"theme": theme, "match_count": len(matches), "matches": matches}
    return {"theme": theme, "match_count": len(matches)}


def check_title_length(title: str) -> dict:
    return {"chars": len(title), "ok_for_shorts": len(title) <= 60}


def next_slot(day_offset: int = 1) -> dict:
    return {"slot": f"tomorrow 19:00 WIB (+{day_offset}d)", "posts_that_day": 5}


TOOLS = {
    "check_duplicate": lambda args: check_duplicate(args["title"], args.get("verbose", False)),
    "check_title_length": lambda args: check_title_length(args["title"]),
    "next_slot": lambda args: next_slot(args.get("day_offset", 1)),
}


# --- Deterministic local model simulation -----------------------------------
def simulate_model(prompt: str) -> dict:
    """Same input shape as a chat completion: text + a requested tool call.

    Behaviour is keyed to what is actually in the prompt, which is the bug:
    when the full archive is stuffed in, the model anchors on an old episode
    and invents a `publish_video` tool that does not exist.
    """
    latency_s = min(0.30, estimate_tokens(prompt) * 0.00008)
    time.sleep(latency_s)  # really slept, really measured by the span
    if "FULL ARCHIVE" in prompt:
        reply = "Reuse this proven hook: Ep.001 Kentongan berbunyi sendiri tengah malam"
        tool_call = {"name": "publish_video", "arguments": {"title": reply}}
    else:
        reply = "Ep.181 Lonceng Sepeda di Gang Sempit berbunyi tanpa pengendara"
        tool_call = {"name": "check_duplicate", "arguments": {"title": reply}}
    return {
        "text": reply,
        "tool_call": tool_call,
        "input_tokens": estimate_tokens(prompt),
        "output_tokens": estimate_tokens(reply),
        "finish_reason": "tool_calls",
    }


def build_prompt(mode: str, attempt: int) -> str:
    if mode == "buggy":
        archive = "\n".join(ARCHIVE)
        return (f"FULL ARCHIVE of past episodes (do not repeat):\n{archive}\n\n"
                f"Task: {TASK}\nAttempt {attempt}.")
    recent = "\n".join(ARCHIVE[-14:])
    return (f"Recent episodes only (older ones are hash-checked by a tool):\n{recent}\n\n"
            f"Task: {TASK}\nAllowed tools: {sorted(ALLOWED_TOOLS)}.")


# --- Agent loop ---------------------------------------------------------------
def run_agent(mode: str, tracer: Tracer) -> dict:
    conversation_id = f"hookcheck-{mode}-{hashlib.sha256((mode + TASK).encode()).hexdigest()[:8]}"
    if tracer.sentry_enabled:
        sentry_sdk.new_trace()
        if sentry_ai is not None:
            sentry_ai.set_conversation_id(conversation_id)

    counters = {"model_calls": 0, "tool_calls": 0, "tool_errors": 0,
                "blocked_tool_calls": 0, "input_tokens": 0, "output_tokens": 0}
    final_title = None
    max_attempts = 4 if mode == "buggy" else 1

    with tracer.span("invoke_agent HookCheck", "gen_ai.invoke_agent", {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": "HookCheck",
        "gen_ai.conversation.id": conversation_id,
        "hookcheck.mode": mode,
        "hookcheck.archive_size": len(ARCHIVE),
    }) as root:
        for attempt in range(1, max_attempts + 1):
            prompt = build_prompt(mode, attempt)
            with tracer.span(f"chat {MODEL}", "gen_ai.chat", {
                "gen_ai.operation.name": "chat",
                "gen_ai.provider.name": PROVIDER,
                "gen_ai.request.model": MODEL,
                "gen_ai.agent.name": "HookCheck",
                "gen_ai.conversation.id": conversation_id,
                "hookcheck.attempt": attempt,
                "hookcheck.prompt_chars": len(prompt),
            }) as chat:
                result = simulate_model(prompt)
                counters["model_calls"] += 1
                counters["input_tokens"] += result["input_tokens"]
                counters["output_tokens"] += result["output_tokens"]
                chat.set_attribute("gen_ai.usage.input_tokens", result["input_tokens"])
                chat.set_attribute("gen_ai.usage.output_tokens", result["output_tokens"])
                chat.set_attribute("gen_ai.usage.total_tokens",
                                   result["input_tokens"] + result["output_tokens"])
                chat.set_attribute("gen_ai.response.finish_reasons", result["finish_reason"])
                chat.set_attribute("gen_ai.output.messages",
                                   json.dumps([{"role": "assistant", "content": result["text"]}]))

            call = result["tool_call"]
            # v2 guard: validate against the allowlist BEFORE executing.
            if mode == "fixed" and call["name"] not in ALLOWED_TOOLS:
                counters["blocked_tool_calls"] += 1
                continue

            counters["tool_calls"] += 1
            with tracer.span(f"execute_tool {call['name']}", "gen_ai.execute_tool", {
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": call["name"],
                "gen_ai.conversation.id": conversation_id,
                "gen_ai.tool.call.arguments": json.dumps(call["arguments"]),
            }) as tool_span:
                if call["name"] not in TOOLS:
                    counters["tool_errors"] += 1
                    tool_span.set_error("UnknownTool")
                    tool_span.set_attribute("gen_ai.tool.call.result",
                                            json.dumps({"error": f"unknown tool: {call['name']}"}))
                    if attempt < max_attempts:
                        continue  # buggy loop retries, re-sending the whole archive
                    # final attempt falls through to the verbose duplicate check
                else:
                    tool_result = TOOLS[call["name"]](call["arguments"])
                    tool_span.set_attribute("gen_ai.tool.call.result", json.dumps(tool_result))

            if mode == "buggy" and attempt == max_attempts:
                # Last retry finally checks duplicates, verbosely.
                counters["tool_calls"] += 1
                with tracer.span("execute_tool check_duplicate", "gen_ai.execute_tool", {
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": "check_duplicate",
                    "gen_ai.conversation.id": conversation_id,
                    "gen_ai.tool.call.arguments": json.dumps({"title": result["text"], "verbose": True}),
                }) as tool_span:
                    dup = check_duplicate(result["text"], verbose=True)
                    tool_span.set_attribute("gen_ai.tool.call.result", json.dumps(dup))
                    tool_span.set_attribute("hookcheck.duplicate_matches", dup["match_count"])
                final_title = result["text"] + "  <-- duplicate of an old episode"

            if mode == "fixed":
                final_title = result["text"]
                for extra_name, extra_args in [
                    ("check_title_length", {"title": final_title}),
                    ("next_slot", {"day_offset": 1}),
                ]:
                    counters["tool_calls"] += 1
                    with tracer.span(f"execute_tool {extra_name}", "gen_ai.execute_tool", {
                        "gen_ai.operation.name": "execute_tool",
                        "gen_ai.tool.name": extra_name,
                        "gen_ai.conversation.id": conversation_id,
                        "gen_ai.tool.call.arguments": json.dumps(extra_args),
                    }) as tool_span:
                        tool_span.set_attribute(
                            "gen_ai.tool.call.result",
                            json.dumps(TOOLS[extra_name](extra_args)))

        counters["total_tokens"] = counters["input_tokens"] + counters["output_tokens"]
        counters["cost_usd"] = 0.0  # local model, $0 by construction
        for key, value in counters.items():
            root.set_attribute(f"hookcheck.{key}", value)
        root.set_attribute("gen_ai.output.messages",
                           json.dumps([{"role": "assistant", "content": final_title}]))

    return {"mode": mode, "conversation_id": conversation_id,
            "final_title": final_title, **counters}


def init_sentry() -> bool:
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    if sentry_sdk is None:
        print("SENTRY_DSN is set but sentry-sdk is not installed; "
              "run: pip install sentry-sdk==3.1.0", file=sys.stderr)
        return False
    sentry_sdk.init(
        dsn=dsn,
        traces_sample_rate=1.0,
        release="hookcheck@0.1.0",
        data_collection={"gen_ai": {"record_inputs": True, "record_outputs": True}},
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["buggy", "fixed", "both"], default="both")
    parser.add_argument("--out", default="traces", help="directory for local trace JSON")
    args = parser.parse_args()

    sentry_enabled = init_sentry()
    modes = ["buggy", "fixed"] if args.mode == "both" else [args.mode]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    summaries = {}

    for mode in modes:
        tracer = Tracer(sentry_enabled)
        started = time.perf_counter()
        summary = run_agent(mode, tracer)
        summary["wall_ms"] = round((time.perf_counter() - started) * 1000, 1)
        summary["sent_to_sentry"] = sentry_enabled
        summaries[mode] = summary
        (out_dir / f"trace-{mode}.json").write_text(
            json.dumps({"summary": summary, "spans": tracer.spans}, indent=2),
            encoding="utf-8")
        print(f"[{mode}] conversation={summary['conversation_id']} "
              f"model_calls={summary['model_calls']} tool_calls={summary['tool_calls']} "
              f"tool_errors={summary['tool_errors']} "
              f"tokens={summary['total_tokens']} "
              f"(in={summary['input_tokens']} out={summary['output_tokens']}) "
              f"wall_ms={summary['wall_ms']} cost=${summary['cost_usd']:.2f} "
              f"sentry={'yes' if sentry_enabled else 'no (local only)'}")
        print(f"[{mode}] final: {summary['final_title']}")

    if len(summaries) == 2:
        b, f = summaries["buggy"], summaries["fixed"]
        cut = 100 * (1 - f["total_tokens"] / b["total_tokens"])
        print(f"\nToken cut: {b['total_tokens']} -> {f['total_tokens']} "
              f"({cut:.1f}% fewer), model calls {b['model_calls']} -> {f['model_calls']}, "
              f"tool errors {b['tool_errors']} -> {f['tool_errors']}")
    if sentry_enabled:
        sentry_sdk.flush(timeout=10)
        print("Flushed spans to Sentry. Check Explore -> Agents / Conversations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
