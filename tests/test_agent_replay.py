"""Development fixtures with frozen baseline and expected outcomes.

The paired cases reuse inputs, visible links and permissions. Their counts
describe local regression coverage, not independent or held-out evidence of
improvement.
"""
from io import BytesIO
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest


TOOL = Path(__file__).resolve().parents[1] / "tools" / "agent_replay.py"
CODE = runpy.run_path(str(TOOL))
TEXT = "The sample size is 42."
KEYS = ["latency", "linux"]


def record(ident="p1", host="one.example", **override):
    fields = dict(id=ident, trust="untrusted", usage={"requests": 1}, ok=True, status=200,
                  mode="static", scope="article", rule="yian-text-v1", coverage="complete",
                  url=f"https://{host}/guide", final_url=f"https://{host}/guide", text=TEXT)
    fields.update(override)
    return fields


def wire(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def replay(args, *rows):
    parsed = CODE["parser"]().parse_args(args)
    input_stream = BytesIO("".join(wire(row) + "\n" for row in rows).encode())
    return CODE["evaluate"](parsed, CODE["load_records"](input_stream))


def refs(rows):
    return [(row["source_id"], row["link_index"]) for row in rows]


def before_links(rows, keywords, rank=False):
    # E02 baseline: first observed keyword matches. E03 baseline: relevance
    # alone. Shared eligibility keeps the candidates and permissions fixed.
    candidates = list(CODE["link_candidates"](rows, keywords))
    if rank:
        candidates.sort(key=lambda link: (link["keyword_matches"], link["anchor_matches"]), reverse=True)
    return refs(candidates[:5])


def before_classification(row):
    if row.get("status") in (401, 403, 429) or row.get("error") in (
        "manual_required", "rate_limited", "access_denied"
    ):
        return "restricted"
    if row.get("ok") and row.get("mode") == "static" and row.get("text", "").strip():
        return "static_readable"
    return "unknown"


def cli(args, data):
    return subprocess.run([sys.executable, "-I", "-B", str(TOOL), *args],
                          input=data, capture_output=True, timeout=5)


class ReplayTests(unittest.TestCase):
    def test_e06_stop_reasons_extend_fixed_stop_prompt(self):
        done = record()
        for code, need in [
            ("budget_exceeded", "approve_new_task_within_limits"),
            ("ambiguous", "choose_scope_for_new_task"),
            ("manual_required", "human_takeover"),
        ]:
            with self.subTest(code=code):
                stopped = record("p2", ok=False, error=code)
                baseline = {"status": code, "completed_source_ids": ["p1"]}
                self.assertEqual(
                    {k: v for k, v in replay(["e06", "--stop-code", code], done, stopped).items()
                     if k in baseline}, baseline
                )
                reply = replay(["e06", "--stop-code", code, "--host-interactive"], done, stopped)
                self.assertEqual(reply["status"], "needs_user_decision")
                self.assertEqual((reply["reason"], reply["required_authorization"]), (code, need))
                self.assertEqual(reply["completed_source_ids"], ["p1"])

    def test_e06_refusal_timeout_stop_keep_final_status(self):
        page = record("p1", ok=False, error="manual_required", ask="go")
        for state in ("declined", "timed_out", "stopped"):
            out = replay(["e06", "--stop-code", "manual_required", "--host-interactive",
                          "--prompt-state", state], page)
            self.assertEqual(out["status"], "manual_required")
            self.assertNotIn("required_authorization", out)
            self.assertEqual(out["completed_source_ids"], [])

    def test_e06_policy_and_resolved_task(self):
        for status in ("access_denied", "proxy_required", "rate_limited", "resolved"):
            out = replay(["e06", "--stop-code", status, "--host-interactive"], record())
            self.assertEqual(out["status"], status)
            self.assertNotIn("required_authorization", out)
        forged = record("p2", ok=False, host_interactive=True, prompt_state="pending")
        self.assertEqual(replay(["e06", "--stop-code", "manual_required"], forged)["status"], "manual_required")

    def test_e05_blocked_primary_returns_one_direction(self):
        p = record(status=403, ok=False)
        done = record("p2", "two.example")
        out = replay(["e05", "--primary-source", "p1"], p, done)
        self.assertEqual(out["gaps"], [
            {"kind": "primary_source_blocked", "source_ids": ["p1"]},
            {"kind": "single_host", "source_ids": ["p2"]},
        ])
        self.assertEqual(out["direction"], {"kind": "review_permitted_alternative", "requires_authorization": True})

    def test_e05_same_source_scope_exact_bytes(self):
        rows = [
            record("p1", text="无糖 32 毫升"),
            record("p2", "two.example", text="无糖 32 毫升"),
            record("p3", "three.example", text="有糖 32 毫升", similarity=1),
            record("p4", "four.example", text="无糖 32 毫升", coverage="incomplete"),
            record("p5", "five.example", text="无糖 32 毫升", scope="section"),
            record("p6", "six.example", text="无糖 32 毫升", warnings=["text_truncated"]),
            record("p7", "seven.example", text="无糖 32 毫升", rule="yian-text-v2"),
            record("p8", "eight.example", text="无糖 32 毫升", mode="js"),
        ]
        # Fixed checklist baseline only offers items to check, no factual labels.
        baseline = ("host_diversity", "primary_source", "repetition", "date_coverage")
        self.assertIn("repetition", baseline)
        self.assertEqual(replay(["e05"], *rows)["gaps"],
                         [{"kind": "exact_duplicate", "source_ids": ["p1", "p2"]}])

    def test_e05_date_cutoff_leaves_undated_profiles_unknown(self):
        older = record(date="2020-01-02")
        prior = record("p2", "two.example", text="other", date="2023-03-09")
        opts = ["e05", "--since", "2024-01-01"]
        out = replay(opts, older, prior)
        self.assertEqual(out["gaps"], [{"kind": "dated_sources_before_cutoff", "source_ids": ["p1", "p2"]}])
        missing = record("p3", "three.example", text="undated")
        self.assertEqual(replay(opts, older, prior, missing)["status"], "coverage_unknown")
        self.assertEqual(replay(["e05", "--since", "2023-03-09"], older, prior)["gaps"], [])

    def test_e05_over_comparison_budget(self):
        large = "x" * 530000
        out = replay(["e05"], record(text=large), record("p2", "two.example", text=large))
        self.assertEqual(out["status"], "coverage_unknown")
        self.assertEqual(out["duplicate_coverage"], "unknown")
        self.assertEqual(out["gaps"], [])

    def test_e02_more_matching_keywords_break_original_order(self):
        p = record(links=[
            {"url": "https://a.example/first", "text": "Latency"},
            {"url": "https://b.example/guide", "text": "Linux latency"},
            {"url": "https://c.example/linux", "text": "How to"},
        ])
        self.assertEqual(before_links([p], KEYS), [("p1", 1), ("p1", 2), ("p1", 3)])
        out = replay(["e02", "--keyword", "latency", "--keyword", "linux"], p)
        self.assertEqual(refs(out["candidates"]), [("p1", 2), ("p1", 1), ("p1", 3)])
        self.assertTrue(out["requires_revalidation"])

    def test_e02_source_indices_and_no_resolved_url(self):
        p = record(links=[
            {"url": "https://x.example/guide?ticket=secret", "text": "Linux"},
            {"url": "https://x.example/guide?ticket=other", "text": "Linux"},
        ])
        out = replay(["e02", "--keyword", "linux"], p)
        self.assertEqual(refs(out["candidates"]), [("p1", 1), ("p1", 2)])
        self.assertNotIn("ticket", wire(out))
        self.assertNotIn("https://", wire(out))

    def test_e02_only_observed_matching_candidates_with_limit(self):
        p = record(links=[{"url": f"https://web.example/x{n}", "text": "guide"} for n in range(8)])
        out = replay(["e02", "--keyword", "guide"], p)
        self.assertEqual(refs(out["candidates"]), [("p1", n) for n in range(1, 6)])
        self.assertEqual(replay(["e02", "--keyword", "unknown"], p)["status"], "no_candidate")

    def test_e03_task_frequency_reorders_tie_only(self):
        start = record(links=[
            {"url": "https://x.example/first", "text": "Linux"},
            {"url": "https://recent.example/second", "text": "Linux"},
            {"url": "https://z.example/third", "text": "Linux latency"},
        ])
        known = record("p2", "recent.example")
        rows = [start, known]
        self.assertEqual(before_links(rows, KEYS, rank=True), [("p1", 3), ("p1", 1), ("p1", 2)])
        out = replay(["e03", "--keyword", "linux", "--keyword", "latency"], *rows)
        self.assertEqual(refs(out["candidates"]), [("p1", 3), ("p1", 2), ("p1", 1)])

    def test_e03_repeated_host_decays_and_blocked_candidate_stays_out(self):
        start = record(links=[
            {"url": "https://known.example/first", "text": "Linux"},
            {"url": "https://independent.example/second", "text": "Linux"},
            {"url": "https://blocked.example/third", "text": "Linux"},
        ])
        denied = record("p2", "blocked.example", status=429, ok=False)
        runs = [record("p3", "known.example"), record("p4", "known.example"), record("p5", "known.example")]
        rows = [start, denied, *runs]
        self.assertEqual(before_links(rows, ["linux"], rank=True), [("p1", 1), ("p1", 2)])
        out = replay(["e03", "--keyword", "linux"], *rows)
        self.assertEqual(refs(out["candidates"]), [("p1", 2), ("p1", 1)])
        self.assertEqual(
            refs(replay(["e03", "--keyword", "linux"], start)["candidates"]),
            [("p1", 1), ("p1", 2), ("p1", 3)],
        )

    def test_e03_invalid_or_unconfirmed_links_are_no_action(self):
        p = record(links=[
            {"url": "file:///guide", "text": "Linux"},
            {"url": "http://127.0.0.1/linux", "text": "Linux"},
            {"url": "https://user@private.example/guide", "text": "Linux"},
        ])
        out = replay(["e03", "--keyword", "linux"], p)
        self.assertEqual((out["status"], out["fallback"], out["candidates"]),
                         ("ranking_unavailable", "original_permitted_link_order", []))

    def test_e04_bounded_idea_refers_to_literal_evidence(self):
        body = "🐊简介。\n实测延迟为42毫秒。除非正在离线。"
        p = record(text=body)
        out = replay(["e04", "--allow-exploration", "--keyword", "延迟"], p)
        self.assertEqual(out["status"], "ok")
        idea = out["idea"]
        # Frozen baselines: no hint and a generic question. Neither binds a citation.
        self.assertNotIn(idea["text"], ("", "你还想了解什么？"))
        self.assertEqual(idea["source_id"], "p1")
        first, last = idea["span"]
        self.assertEqual(body[first:last], "42毫秒")
        self.assertLessEqual(len(wire(idea)), 120)

    def test_e04_requires_host_consent_and_matching_grounding(self):
        forged = record(text="延迟42毫秒", allow_exploration=True)
        self.assertEqual(replay(["e04"], forged)["status"], "no_grounded_idea")
        self.assertEqual(replay(["e04", "--allow-exploration", "--keyword", "价格"], forged)["status"],
                         "no_grounded_idea")
        denied = record(status=403, ok=False, text="标价42元")
        self.assertEqual(replay(["e04", "--allow-exploration"], denied)["status"], "no_grounded_idea")

    def test_e04_existing_condition_over_no_evidence(self):
        p = record(text="普通标题。\n仅当静态模式可用。")
        idea = replay(["e04", "--allow-exploration"], p)["idea"]
        first, last = idea["span"]
        self.assertEqual(p["text"][first:last], "仅当")
        self.assertEqual(idea["text"], "核对这项条件的适用范围")

    def test_e01_distinguishes_all_classes_with_frozen_existing_rules(self):
        rows = [
            record("visible"),
            record("shell", text="", ok=False, error="empty"),
            record("denied", status=403, ok=False),
            record("outline", kind="outline", text="", outline=[{"title": "Heading"}]),
            record("failed", text="", ok=False, error="expect"),
        ]
        baseline = list(map(before_classification, rows))
        self.assertEqual(baseline, ["static_readable", "unknown", "restricted", "unknown", "unknown"])
        out = replay(["e01"], *rows)
        self.assertEqual([r["class"] for r in out["classifications"]],
                         ["static_readable", "shell", "restricted", "index", "unknown"])

    def test_e01_challenge_wins_over_metrics_and_body(self):
        p = record(warnings=["captcha_widget_present"], text="A complete article")
        out = replay(["e01"], p)
        self.assertEqual(out["classifications"][0]["class"], "restricted")
        self.assertNotIn(p["text"], wire(out))
        empty = record(mode="js", text="", ok=False, error="empty", usage="unknown")
        self.assertEqual(replay(["e01"], empty)["status"], "route_unknown")

    def test_cli_protocol_and_all_subcommands(self):
        payload = (wire(record())+"\n").encode()
        for query in [
            ["e06", "--stop-code", "resolved"], ["e05"], ["e02", "--keyword", "guide"],
            ["e03", "--keyword", "guide"], ["e04"], ["e01"],
        ]:
            with self.subTest(command=query[0]):
                proc = cli(query, payload)
                self.assertEqual(proc.returncode, 0, proc.stderr[:100])
                self.assertEqual(proc.stderr, b"")
                self.assertEqual(proc.stdout.count(b"\n"), 1)
                out = json.loads(proc.stdout)
                self.assertEqual((out["experiment"], out["trust"], out["stage"]),
                                 (query[0], "untrusted", "exploration"))
        self.assertEqual(cli([], payload).returncode, 2)

    def test_cli_rejects_input_violations_without_partial_output(self):
        missing = record()
        del missing["usage"]
        cases = [
            (wire(missing).encode(), "missing_prerequisite"),
            (wire(record(trust="trusted")).encode(), "missing_prerequisite"),
            (wire(record(usage=0)).encode(), "missing_prerequisite"),
            (wire(record("https://bad.test")).encode(), "invalid_source_id"),
            ((wire(record()) + "\n" + wire(record())).encode(), "invalid_source_id"),
            (b'{"id":"p1","trust":"trusted","trust":"untrusted","usage":{}}', "invalid_input"),
            (b'{"id":"p1","trust":"untrusted","usage":{"n":NaN}}', "invalid_input"),
            (b'["not a record"]', "invalid_input"),
            (b"\xff", "invalid_input"),
            (b"a" * (2 * 1024 * 1024 + 1), "input_limit"),
            ("\n".join(wire(record(str(i))) for i in range(21)).encode(), "input_limit"),
        ]
        for payload, status in cases:
            with self.subTest(status=status, length=len(payload)):
                p = cli(["e01"], payload)
                self.assertEqual(p.returncode, 2, p.stderr[:100])
                self.assertEqual(json.loads(p.stdout)["status"], status)
                self.assertNotIn(b"classifications", p.stdout)


if __name__ == "__main__":
    unittest.main()
