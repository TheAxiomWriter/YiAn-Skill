"""Local acceptance cases for the opt-in record review commands."""

from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
import sys
import unittest
from unittest.mock import patch


TOOL = Path(__file__).resolve().parents[1] / "tools" / "review_text.py"
LIB = runpy.run_path(str(TOOL))
dedup = LIB["dedup"]
expand = LIB["expand"]
diff = LIB["diff"]
similarity = LIB["similarity"]
json_bytes = LIB["json_bytes"]

LONG = "正文🧭e\u0301，价格 35 元。\r\n\t代码  x += 1。\n" * 40
INTRO = (
    "社区杂货铺提供预约和自提两种服务。订货前请核对版本并确认受理区域。"
    "订单生成时会显示商品规格和送达窗口。特殊时段的取货地点安排在东门。"
    "用户可以通过原订单查看包裹标识和联系窗口。公告只说明本季度服务规则。"
    "周末仍保留预约功能，节日咨询答复可能延后。"
)


def record(name, text, **overrides):
    return {
        "id": name, "index": 1, "observed_at": "2026-12-31T05:00:00Z",
        "url": "https://example.org/article", "final_url": "https://example.org/article",
        "ok": True, "status": 200, "trust": "untrusted", "title": "标题",
        "author": None, "date": None, "warnings": [], "mode": "static", "scope": "article",
        "rule": "yian-text-v1", "coverage": "complete", "text": text,
        "links": [{"url": "https://example.org/metadata", "text": "来源"}],
        **overrides,
    }


def replay_changes(before, after, changes):
    """Rebuild the new text from old text plus only the supplied new spans."""
    cursor = 0
    rebuilt = []
    for item in changes:
        lo, hi = item["old"]
        nlo, nhi = item["new"]
        if not cursor <= lo <= hi <= len(before) or not 0 <= nlo <= nhi <= len(after):
            raise AssertionError("out-of-order or invalid code point interval")
        rebuilt.append(before[cursor:lo])
        rebuilt.append(after[nlo:nhi])
        cursor = hi
    rebuilt.append(before[cursor:])
    return "".join(rebuilt)


class ExactDedup(unittest.TestCase):
    def test_preserves_distinct_sources_metadata_and_actual_output_gain(self):
        a = record("原件🧭", LONG, title="另题", author="甲", independent_evidence={"ranges": [[0, 3]]})
        b = record(
            "quote\"\\id", LONG, index=2, title="专题再录", author="乙", date="2024-07-01",
            url="https://other.test/article?variant=2", final_url="https://other.test/print?raw=1",
            warnings=["source_warning"], custom={"note": ["独立", {"counter": 5}]},
        )
        c = record("第三来源", LONG, index=3, legacy_body_from="original metadata")
        rows = [a, b, c]
        before = deepcopy(rows)
        view = dedup(rows)
        self.assertEqual(view["status"], "dedup_folded")
        self.assertEqual([r["id"] for r in view["records"]], [r["id"] for r in rows])
        self.assertEqual(view["records"][0], a)
        self.assertEqual(view["records"][1], {k: v for k, v in b.items() if k != "text"})
        self.assertEqual(view["records"][2], {k: v for k, v in c.items() if k != "text"})
        self.assertEqual([r["body_from"] for r in view["body_refs"]], [a["id"], a["id"]])
        self.assertEqual(rows, before)
        whole = expand(view)
        self.assertEqual(whole["records"], before)
        self.assertEqual(expand(view, b["id"])["records"], [b])
        self.assertEqual(view["unfolded_bytes"], len(json_bytes(whole)))
        self.assertEqual(view["output_bytes"], len(json_bytes(view)))
        self.assertLess(len(json_bytes(view)), len(json_bytes(whole)))

    def test_same_prefix_different_tail_neither_query_nor_prefix_proves_equality(self):
        for left, right in (
            ("费用5公斤", "费用5克"), ("费用38元", "费用39元"),
            ("可以退款", "不可退款"), ("a  = 1", "a = 1"), ("行尾\r\n", "行尾\n"),
        ):
            with self.subTest(left=left, right=right):
                rows = [
                    record("a", LONG + left, url="https://unit.test/item?version=1"),
                    record("b", LONG + right, url="https://unit.test/item?version=2"),
                ]
                view = dedup(rows)
                self.assertEqual(view["status"], "dedup_skipped")
                self.assertEqual(view["records"], rows)

    def test_simulated_digest_collision_still_compares_body_bytes(self):
        rows = [record("a", LONG + "甲"), record("b", LONG + "乙"),
                record("c", LONG + "甲"), record("d", LONG + "乙")]
        with patch.dict(dedup.__globals__, {"sha256": lambda _body: "0" * 64}):
            view = dedup(rows)
            self.assertEqual(view["status"], "dedup_folded")
            self.assertEqual([(r["id"], r["body_from"]) for r in view["body_refs"]],
                             [("c", "a"), ("d", "b")])
            self.assertEqual(expand(view)["records"], rows)

    def test_incomparable_or_incomplete_is_kept_even_if_bytes_match(self):
        for override in (
            {"coverage": "unknown"}, {"coverage": "incomplete"}, {"coverage": None},
            {"scope": "section"}, {"rule": "yian-text-v2"}, {"mode": "js"},
            {"ok": False}, {"status": 403}, {"truncated": True},
            {"warnings": ["text_truncated"]}, {"kind": "section"},
        ):
            with self.subTest(override=override):
                rows = [record("a", LONG), record("b", LONG, **override)]
                self.assertEqual(dedup(rows)["records"], rows)
        js = [record("a", LONG, mode="js"), record("b", LONG, mode="js", warnings=["timers_pending"])]
        self.assertEqual(dedup(js)["records"], js)

    def test_tiny_exact_duplicate_has_no_serialized_net_gain(self):
        rows = [record("a", "短"), record("b", "短")]
        answer = dedup(rows)
        self.assertEqual(answer["status"], "dedup_skipped")
        self.assertEqual(answer["reason"], "no_net_savings")
        self.assertLessEqual(answer["candidate_net_bytes"], 0)
        self.assertEqual(answer["records"], rows)

    def test_missing_stale_forward_or_chained_anchor_fails_closed(self):
        folded = dedup([record("a", LONG), record("b", LONG), record("c", LONG)])
        self.assertEqual(folded["status"], "dedup_folded")
        missing = deepcopy(folded)
        del missing["records"][0]
        stale = deepcopy(folded)
        stale["records"][0]["text"] = "错" + LONG[1:]
        forward = deepcopy(folded)
        forward["body_refs"][0]["body_from"] = "c"
        chained = deepcopy(folded)
        chained["body_refs"][1]["body_from"] = "b"
        for bad in (missing, stale, forward, chained):
            self.assertEqual(expand(bad), {"status": "reference_missing"})

    def test_comparison_budget_does_not_fold_a_subset(self):
        large = "x" * ((LIB["MAX_BODY_BYTES"] // 2) + 1)
        rows = [record("a", large), record("b", large)]
        view = dedup(rows)
        self.assertEqual(view["reason"], "comparison_budget")
        self.assertEqual(view["records"], rows)


class VersionDiff(unittest.TestCase):
    def test_pure_delete_is_a_change_with_exact_ranges(self):
        old_body, new_body = "章🧭e\u0301\n删除条款 \t\n保留。\n", "章🧭e\u0301\n保留。\n"
        rows = [record("old", old_body), record("new", new_body)]
        result = diff(rows, "old", "new", True)
        self.assertEqual(result["status"], "diff_ready")
        self.assertTrue(result["has_changes"])
        self.assertEqual((result["added_lines"], result["removed_lines"], result["changed_lines"]), (0, 1, 0))
        removed, = result["changes"]
        self.assertEqual(removed["op"], "removed")
        self.assertEqual(old_body[slice(*removed["old"])], "删除条款 \t\n")
        self.assertEqual(new_body[slice(*removed["new"])], "")
        self.assertEqual(replay_changes(old_body, new_body, result["changes"]), new_body)

    def test_unicode_unique_rewrite_and_insert(self):
        old_body = "前言🧭e\u0301\n价格 5 元，可以取消。\n限制\n末尾\n"
        new_body = "前言🧭e\u0301\n价格 6 元，不可取消。\n限制\n补充 🪐 \t\n末尾\n"
        changes = diff([record("old", old_body), record("new", new_body)], "old", "new", True)
        self.assertEqual((changes["changed_lines"], changes["added_lines"]), (1, 1))
        revised, extra = changes["changes"]
        self.assertEqual(old_body[slice(*revised["old"])], "价格 5 元，可以取消。\n")
        self.assertEqual(new_body[slice(*revised["new"])], "价格 6 元，不可取消。\n")
        self.assertEqual(new_body[slice(*extra["new"])], "补充 🪐 \t\n")
        self.assertEqual(replay_changes(old_body, new_body, changes["changes"]), new_body)

    def test_repeat_alignment_and_reordering_never_match_an_ambiguous_rewrite(self):
        examples = [
            ("起\n重复\n原句\n重复\n尾", "起\n重复\n改句\n重复\n尾"),
            ("起\n甲\n乙\n尾\n", "起\n乙\n甲\n尾\n"),
            ("起\r\n乙\r\n尾\r\n", "起\n乙\n尾\n"),
        ]
        for old_body, new_body in examples:
            with self.subTest(new_body=new_body):
                result = diff([record("old", old_body), record("new", new_body)], "old", "new", True)
                self.assertTrue(result["has_changes"])
                self.assertEqual(result["changed_lines"], 0)
                self.assertGreater(result["removed_lines"], 0)
                self.assertGreater(result["added_lines"], 0)
                self.assertEqual(replay_changes(old_body, new_body, result["changes"]), new_body)

    def test_caller_attestation_source_check_and_version_contract(self):
        before = record("old", "价格不同", same_resource=True)
        plain = record("new", "新价格", same_resource=True)
        self.assertEqual(diff([before, plain], "old", "new", False)["status"], "incomparable")
        variants = (
            {"url": "http://example.org/article"}, {"url": "https://example.org:444/article"},
            {"url": "https://example.org/other"}, {"url": "https://example.org/article?v=2"},
            {"final_url": "https://changed.test/article"}, {"rule": "v2"},
            {"scope": "section"}, {"coverage": "unknown"},
        )
        for overrides in variants:
            with self.subTest(overrides=overrides):
                current = dict(plain, **overrides)
                self.assertEqual(diff([before, current], "old", "new", True)["status"], "incomparable")
        old_digest_only = {k: v for k, v in before.items() if k != "text"}
        old_digest_only["content_sha256"] = "0" * 64
        self.assertEqual(diff([old_digest_only, plain], "old", "new", True)["status"], "incomparable")
        self.assertEqual(diff([plain], "old", "new", True)["status"], "baseline_missing")
        port_alias = dict(plain, url="https://EXAMPLE.org:443/article")
        self.assertEqual(diff([before, port_alias], "old", "new", True)["status"], "diff_ready")

    def test_diff_incomplete_preserves_both_full_inputs(self):
        large = "重复\n" * (LIB["MAX_DIFF_LINES"] + 1)
        rows = [record("old", large + "原文"), record("new", large + "新文")]
        result = diff(rows, "old", "new", True)
        self.assertEqual(result["status"], "diff_incomplete")
        self.assertEqual(result["records"], rows)
        self.assertNotIn("changes", result)

    def test_unchanged_article_reports_no_operations(self):
        result = diff([record("old", "同一行\n"), record("new", "同一行\n")], "old", "new", True)
        self.assertEqual(result["status"], "diff_ready")
        self.assertEqual(result["changes"], [])
        self.assertFalse(result["has_changes"])


class SimilarityReview(unittest.TestCase):
    def test_opposite_conclusion_and_price_stay_visible_in_similar_template(self):
        a = INTRO + "商品售价 48 元。材料满足条件，可以退款。"
        b = INTRO + "商品售价 68 元。材料满足条件，不可退款。"
        docs = [record("a", a, title="第一次通知"), record("b", b, title="第二次通知", author="另一个人")]
        result = similarity(docs)
        self.assertEqual(result["records"], docs)
        self.assertNotIn("body_refs", result)
        pair, = result["pairs"]
        self.assertEqual(pair["status"], "similarity_suggestion")
        self.assertEqual(result["meaning"], "lexical_overlap_only")
        self.assertGreaterEqual(pair["score"], 0.85)
        self.assertTrue(pair["matches"])
        for span in pair["matches"]:
            u, v = a[slice(*span["left"])], b[slice(*span["right"])]
            self.assertEqual(u, v)
            self.assertGreaterEqual(len(u), 4)
        left_diff = [a[slice(*x)] for x in pair["different_sentences"]["left"]["ranges"]]
        right_diff = [b[slice(*x)] for x in pair["different_sentences"]["right"]["ranges"]]
        self.assertTrue(any("48 元" in sentence for sentence in left_diff))
        self.assertTrue(any("68 元" in sentence for sentence in right_diff))
        self.assertTrue(any("可以退款" in sentence for sentence in left_diff))
        self.assertTrue(any("不可退款" in sentence for sentence in right_diff))

    def test_independent_comment_and_retitle_neither_delete_source_nor_body(self):
        other = (
            "纪录片把近代航海史改写成三个家庭的记忆。采访强调飓风来临时街道如何疏散。"
            "片尾音乐逐渐消失，接下来是修船匠在港口口述的孤独故事。"
        )
        records = [record("a", INTRO), record("b", other), record("c", INTRO, title="转载改题", author="独立")]
        result = similarity(records)
        self.assertEqual(result["records"], records)
        verdicts = {(p["left_id"], p["right_id"]): p["status"] for p in result["pairs"]}
        self.assertEqual(verdicts[("a", "b")], "below_threshold")
        self.assertEqual(verdicts[("a", "c")], "exact_body")
        self.assertNotIn("body_refs", result)

    def test_insufficient_evidence_or_budget_stays_unknown_with_originals(self):
        for rows in (
            [record("a", "短文"), record("b", "短句")],
            [record("a", INTRO), record("b", INTRO + "新增句子", coverage="incomplete")],
            [record("a", INTRO), record("b", "文" * (LIB["SIM_MAX_CHARS"] + 1))],
        ):
            with self.subTest(text=rows[1]["text"][:15]):
                out = similarity(rows)
                self.assertEqual(out["status"], "similarity_unknown")
                self.assertEqual(out["records"], rows)
                self.assertEqual(out["pairs"][0]["status"], "similarity_unknown")
        docs = [record("a", INTRO + "证据金额3元。"), record("b", INTRO + "证据金额4元。")]
        with patch.dict(similarity.__globals__, {"MAX_SIM_ALIGN_CELLS": 1}):
            out = similarity(docs)
        self.assertEqual(out["status"], "similarity_unknown")
        self.assertEqual(out["reason"], "comparison_budget")
        self.assertEqual(out["records"], docs)

    def test_optional_pair_leaves_other_records_in_original_order(self):
        rows = [record("short", "短"), record("a", INTRO), record("b", INTRO + "新资料")]
        result = similarity(rows, "a", "b")
        self.assertEqual(result["records"], rows)
        pair, = result["pairs"]
        self.assertEqual((pair["left_id"], pair["right_id"]), ("a", "b"))


class Commands(unittest.TestCase):
    def call(self, args, raw):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(TOOL), *args],
            input=raw, capture_output=True, timeout=5,
        )
        self.assertEqual(proc.stderr, b"")
        self.assertTrue(proc.stdout.endswith(b"\n"))
        self.assertEqual(len(proc.stdout.splitlines()), 1)
        return proc.returncode, json.loads(proc.stdout), proc.stdout

    def test_cli_round_trip_and_serialized_net_bytes(self):
        rows = [record("p1", LONG), record("p2", LONG, title="异题")]
        status, view, packed = self.call(["dedup"], b"".join(json_bytes(row) for row in rows))
        self.assertEqual((status, view["status"]), (0, "dedup_folded"))
        code, restored, plain = self.call(["expand"], packed)
        self.assertEqual(code, 0)
        self.assertEqual(restored["records"], rows)
        self.assertEqual(len(plain), view["unfolded_bytes"])
        self.assertEqual(len(packed), view["output_bytes"])
        self.assertLess(len(packed), len(plain))

    def test_explicit_diff_and_similarity_subcommands(self):
        rows = [record("p1", INTRO + "旧条款。"), record("p2", INTRO + "新条款。")]
        code, change, _ = self.call(["diff", "--old", "p1", "--new", "p2", "--same-resource"], json_bytes(rows))
        self.assertEqual((code, change["status"]), (0, "diff_ready"))
        code, result, _ = self.call(["similarity", "--left", "p1", "--right", "p2"], json_bytes(rows))
        self.assertEqual(code, 0)
        self.assertEqual(result["pairs"][0]["status"], "similarity_suggestion")

    def test_input_limit_duplicates_and_missing_reference_are_explicit(self):
        code, failure, _ = self.call(["dedup"], b" " * (LIB["MAX_INPUT_BYTES"] + 1))
        self.assertEqual((code, failure["status"]), (2, "input_budget"))
        code, failure, _ = self.call(["dedup"], b'{"id":"bad","id":"duplicate"}\n')
        self.assertEqual((code, failure["status"]), (2, "duplicate_json_field"))
        code, failure, _ = self.call(["dedup"], json_bytes([record("a", "甲"), record("a", "乙")]))
        self.assertEqual((code, failure["status"]), (2, "missing_or_duplicate_id"))
        view = dedup([record("p1", LONG), record("p2", LONG)])
        code, failure, _ = self.call(["expand", "--id", "gone"], json_bytes(view))
        self.assertEqual((code, failure["status"]), (1, "reference_missing"))


if __name__ == "__main__":
    unittest.main()
