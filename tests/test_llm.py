import json
import unittest
from unittest.mock import patch

from llm import query_codebase


class ExplainableAnswerTests(unittest.TestCase):
    def setUp(self):
        self.chunks = [{
            "name": "get_playlist_generator",
            "type": "function",
            "file": "app.py",
            "start_line": 166,
            "end_line": 168,
            "code": (
                '@st.cache_resource(show_spinner="Loading music library and model...")\n'
                "def get_playlist_generator(data_path: str) -> PlaylistGeneratorWithLlamaIndex:\n"
                "    return PlaylistGeneratorWithLlamaIndex(data_path=data_path)"
            ),
        }]

    def reply(self, text, line, source=1):
        return json.dumps({"statements": [{
            "text": text,
            "sources": [{"id": source, "line": line}],
        }]})

    def test_runtime_metric_is_reported_as_unanswered(self):
        output = json.dumps({"statements": [
            {"text": "The app caches the playlist generator.", "part": 1, "sources": [{"id": 1, "line": 1}]},
            {"text": "Production failures occur five percent of the time.", "part": 2, "sources": [{"id": 1, "line": 1}]},
        ]})
        with patch("llm.ask_llm", return_value=output):
            result = query_codebase("How does it cache the generator, and what percentage of calls fail in production?",
                                    self.chunks, walkthrough=True)
        self.assertEqual([part["answered"] for part in result["coverage"]["parts"]], [True, False])
        self.assertTrue(any("telemetry" in gap for gap in result["coverage"]["gaps"]))
        self.assertNotIn("five percent", result["answer"])

    def test_comparison_uses_changed_lines_instead_of_matching_context(self):
        chunks = [{**self.chunks[0], "version": side, "change_pair": 0, "focus_line": 167,
                   "changed_start": 167, "changed_end": 168, "change": "changed lines",
                   "code": f"def total():\n    subtotal = {value}\n    return subtotal"}
                  for side, value in (("before", 10), ("after", 20))]
        output = json.dumps({"statements": [
            {"text": "The subtotal changed from ten to twenty.",
             "sources": [{"id": 1, "line": 1}, {"id": 2, "line": 1}]}
        ]})
        with patch("llm.ask_llm", return_value=output):
            result = query_codebase("How did it change?", chunks, walkthrough=True, comparison=True)
        self.assertEqual([(item["line"], item["end_line"]) for item in result["evidence"]], [(167, 168), (167, 168)])
        self.assertIn("subtotal = 10", result["evidence"][0]["text"])
        self.assertIn("subtotal = 20", result["evidence"][1]["text"])

    def test_comparison_can_describe_a_new_branch_when_model_abstains(self):
        chunks = [
            {**self.chunks[0], "version": "before", "change_pair": 0, "change": "changed lines",
             "start_line": 7, "end_line": 7, "changed_start": 7, "changed_end": 7, "code": "    score = total / weight"},
            {**self.chunks[0], "version": "after", "change_pair": 0, "change": "changed lines",
             "start_line": 10, "end_line": 13, "changed_start": 10, "changed_end": 13,
             "code": "    if weight:\n        score = total / weight\n    else:\n        score = 1"},
        ]
        with patch("llm.ask_llm", return_value='{"statements":[]}'):
            result = query_codebase("What changed when the weights are zero?", chunks, walkthrough=True, comparison=True)
        self.assertIn("falls back to `1`", result["answer"])
        self.assertEqual([(item["line"], item["end_line"]) for item in result["evidence"]], [(7, 7), (10, 13)])

    def test_walkthrough_keeps_supported_steps_and_requests_more_detail(self):
        steps = [
            {"text": "The function receives the source data path.", "sources": [{"id": 1, "line": 2}]},
            {"text": "The function loads a remote settings file.", "sources": [{"id": 1, "line": 99}]},
            {"text": "The function returns a PlaylistGeneratorWithLlamaIndex object.", "sources": [{"id": 1, "line": 3}]},
        ]
        with patch("llm.ask_llm", return_value=json.dumps({"statements": steps})) as generate:
            result = query_codebase("Walk through the setup.", self.chunks, walkthrough=True)
        self.assertTrue(result["walkthrough"])
        self.assertEqual(len(result["statements"]), 2)
        self.assertNotIn("remote settings", result["answer"])
        self.assertEqual(generate.call_args.kwargs["max_statements"], 8)
        self.assertIn("cross-file calls", generate.call_args.args[0])

    def test_followup_and_selected_line_are_separate_from_current_question(self):
        with patch("llm.ask_llm", return_value=self.reply("The app caches the playlist generator.", 1)) as generate:
            result = query_codebase("Why does this run?", self.chunks,
                                    prior_questions=["How does playlist setup work?"], focus=("app.py", 166))
        prompt = generate.call_args.args[0]
        self.assertTrue(prompt.startswith("Current question: Why does this run?"))
        self.assertIn("Earlier questions (context only)", prompt)
        self.assertIn("Focus on app.py, file line 166, in source 1", prompt)
        self.assertEqual(result["evidence"][0]["line"], 166)

    def test_comparison_coverage_identifies_both_versions_and_open_questions(self):
        chunks = [{**self.chunks[0], "version": side, "code": f"    return {value}",
                   "start_line": 168, "end_line": 168}
                  for side, value in (("before", 10), ("after", 20))]
        output = json.dumps({"statements": [{"text": "The function now returns twenty instead of ten.",
                                              "sources": [{"id": 1, "line": 1}, {"id": 2, "line": 1}]}],
                             "gaps": ["Caller behavior is outside the excerpts."]})
        with patch("llm.ask_llm", return_value=output):
            result = query_codebase("What changed?", chunks, walkthrough=True, comparison=True)
        self.assertEqual(result["coverage"]["cited_versions"], ["after", "before"])
        self.assertEqual(result["coverage"]["paired_statements"], 1)
        self.assertIn("Caller behavior is outside the excerpts.", result["coverage"]["gaps"])

    def test_comparison_pairs_the_matching_change_and_omits_one_sided_claim(self):
        chunks = [{**self.chunks[0], "version": side, "change_pair": 0, "focus_line": 168,
                   "code": f"    return subtotal * {value}", "start_line": 168, "end_line": 168}
                  for side, value in (("before", 1.1), ("after", 1.2))]
        output = json.dumps({"statements": [
            {"text": "The multiplier changed from 1.1 to 1.2.", "sources": [{"id": 1, "line": 1}]},
            {"text": "Callers cache the returned result.", "sources": [{"id": 2, "line": 1}]},
        ]})
        with patch("llm.ask_llm", return_value=output):
            result = query_codebase("What changed?", chunks, walkthrough=True, comparison=True)
        self.assertEqual(result["coverage"]["paired_statements"], 1)
        self.assertEqual([item["source"] for item in result["evidence"]], [1, 2])
        self.assertNotIn("Callers cache", result["answer"])

    def test_explanation_carries_verbatim_evidence_and_line(self):
        output = self.reply(
            "The app passes the data path into a playlist generator and returns it.",
            3,
        )
        with patch("llm.ask_llm", return_value=output):
            result = query_codebase("How is the playlist generator created?", self.chunks)
        self.assertTrue(result["answer"].endswith("[1]"))
        self.assertEqual(result["evidence"][0]["line"], 168)
        self.assertTrue(result["evidence"][0]["text"].startswith("return PlaylistGenerator"))
        self.assertEqual(result["statements"][0]["citations"], result["evidence"])

    def test_repeated_statements_appear_once_with_their_citation(self):
        out = json.loads(self.reply(
            "The app passes the data path into a playlist generator and returns it.", 3,
        ))
        original = out["statements"][0]
        out["statements"].extend([
            {**original, "text": original["text"].upper()},
            {**original, "text": "The generator receives a path to the data."},
        ])
        with patch("llm.ask_llm", return_value=json.dumps(out)):
            result = query_codebase("How is the playlist generator created?", self.chunks)
        self.assertEqual(result["answer"].count("\n\n"), 1)
        self.assertEqual(len(result["statements"]), 2)
        self.assertEqual(result["statements"][0]["citations"], result["evidence"])

    def test_evidence_maps_back_to_window_in_long_function(self):
        from llm import format_answer, references_for

        chunk = {**self.chunks[0], "start_line": 20, "end_line": 41, "matched_context": ["recommendation"]}
        chunk["code"] = "def generate():\n" + ("    prepare_cache()\n" * 20) + "    return recommendation"
        reference, = references_for([chunk], 85)
        self.assertGreater(reference["excerpt_start_line"], chunk["start_line"])
        lines = reference["excerpt"].splitlines()
        number = lines.index("    return recommendation") + 1
        _, evidence, _ = format_answer(self.reply("The function returns a recommendation.", number), [reference])
        self.assertEqual(evidence[0]["line"], 41)

    def test_prompt_echo_with_real_quote_is_rejected(self):
        output = self.reply(
            "Answer the user's question about this repository in plain English.",
            3,
        )
        with patch("llm.ask_llm", return_value=output) as generate:
            result = query_codebase("How is the playlist generator created?", self.chunks)
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(result["evidence"], [])
        self.assertNotIn("plain English", result["answer"])

    def test_return_claim_prefers_the_actual_operation_over_the_signature(self):
        output = self.reply("get_playlist_generator is a function that returns a PlaylistGeneratorWithLlamaIndex object.", 2)
        with patch("llm.ask_llm", return_value=output):
            result = query_codebase("How is the playlist generator created?", self.chunks)
        self.assertEqual(result["evidence"][0]["line"], 168)

    def test_out_of_range_line_and_source_number_are_rejected(self):
        for output in (
            self.reply("The app loads user settings from disk.", 99),
            self.reply("The app returns a playlist generator.", 3, 3),
        ):
            with self.subTest(output=output), patch("llm.ask_llm", return_value=output):
                result = query_codebase("What does the app do?", self.chunks)
                self.assertEqual(result["evidence"], [])
                self.assertEqual(len(result["references"]), 1)
