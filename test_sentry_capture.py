#!/usr/bin/env python3
"""Verify real sentry-sdk spans leave the process, without a Sentry account.

Points a throwaway DSN at a local HTTP capture server and parses the
envelope the SDK sends. Skips cleanly if sentry-sdk is not installed.

    pip install sentry-sdk==3.1.0
    python3 -m unittest test_sentry_capture -v
"""
import gzip
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

try:
    import sentry_sdk  # noqa: F401
    HAS_SDK = True
except ImportError:
    HAS_SDK = False

CAPTURED = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        CAPTURED.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"id":"00000000000000000000000000000000"}')

    def log_message(self, *args):
        pass


@unittest.skipUnless(HAS_SDK, "sentry-sdk not installed")
class SentryCaptureTests(unittest.TestCase):
    def test_spans_emitted_to_local_endpoint(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        os.environ["SENTRY_DSN"] = f"http://public@127.0.0.1:{port}/1"
        try:
            import agent
            self.assertTrue(agent.init_sentry())
            tracer = agent.Tracer(sentry_enabled=True)
            summary = agent.run_agent("fixed", tracer)
            self.assertEqual(summary["model_calls"], 1)
            sentry_sdk.flush(timeout=10)
        finally:
            os.environ.pop("SENTRY_DSN", None)
            server.shutdown()

        self.assertTrue(CAPTURED, "SDK sent nothing to the capture endpoint")
        blob = b"\n".join(CAPTURED).decode("utf-8", "replace")
        for needle in ("gen_ai.invoke_agent", "gen_ai.chat",
                       "gen_ai.execute_tool", "gen_ai.usage.input_tokens",
                       "hookcheck-fixed"):
            self.assertIn(needle, blob)
        # Envelope payloads are JSON lines; make sure at least one parses.
        parsed = 0
        for line in blob.splitlines():
            try:
                json.loads(line)
                parsed += 1
            except ValueError:
                pass
        self.assertGreater(parsed, 0)


if __name__ == "__main__":
    unittest.main()
