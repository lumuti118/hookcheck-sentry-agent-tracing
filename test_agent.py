#!/usr/bin/env python3
"""Stdlib-only tests: python3 -m unittest -v"""
import json
import unittest

import agent


class HookCheckTests(unittest.TestCase):
    def run_mode(self, mode):
        tracer = agent.Tracer(sentry_enabled=False)
        summary = agent.run_agent(mode, tracer)
        return summary, tracer.spans

    def test_archive_is_180(self):
        self.assertEqual(len(agent.ARCHIVE), 180)

    def test_duplicate_check_counts_theme(self):
        result = agent.check_duplicate("Kentongan berbunyi lagi")
        self.assertEqual(result["theme"], "Kentongan")
        self.assertEqual(result["match_count"], 9)
        self.assertNotIn("matches", result)  # fixed path stays terse

    def test_buggy_invents_tool_and_retries(self):
        summary, spans = self.run_mode("buggy")
        self.assertEqual(summary["model_calls"], 4)
        self.assertEqual(summary["tool_errors"], 4)
        root = spans[0]
        self.assertEqual(root["op"], "gen_ai.invoke_agent")
        ops = [c["op"] for c in root["children"]]
        self.assertEqual(ops.count("gen_ai.chat"), 4)
        errors = [c for c in root["children"] if c["status"] == "error"]
        self.assertEqual(len(errors), 4)
        self.assertTrue(all(c["attributes"]["gen_ai.tool.name"] == "publish_video"
                            for c in errors))

    def test_fixed_single_call_no_errors(self):
        summary, spans = self.run_mode("fixed")
        self.assertEqual(summary["model_calls"], 1)
        self.assertEqual(summary["tool_errors"], 0)
        self.assertEqual(summary["tool_calls"], 3)
        root = spans[0]
        chat = [c for c in root["children"] if c["op"] == "gen_ai.chat"][0]
        self.assertGreater(chat["attributes"]["gen_ai.usage.input_tokens"], 0)
        self.assertEqual(chat["attributes"]["gen_ai.request.model"], agent.MODEL)

    def test_token_cut_over_80_percent(self):
        buggy, _ = self.run_mode("buggy")
        fixed, _ = self.run_mode("fixed")
        self.assertLess(fixed["total_tokens"], buggy["total_tokens"] * 0.2)

    def test_span_tree_is_json_and_secret_free(self):
        _, spans = self.run_mode("fixed")
        blob = json.dumps(spans)
        self.assertNotIn("SENTRY_DSN", blob)
        self.assertNotIn("https://", blob)


if __name__ == "__main__":
    unittest.main()
