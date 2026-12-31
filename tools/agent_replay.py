#!/usr/bin/env python3
"""Replay one opt-in YiAn experiment over authorized UTF-8 JSONL on stdin.

Each record requires a task-local id, trust="untrusted", and usage (an object
or the string "unknown"). URLs may be redacted. Only the caller's command-line
options select an experiment or describe user decisions. Output is one JSON
object. These exploratory results do not open pages, invoke models or retain
task state across processes.
"""

import argparse
from collections import Counter
from datetime import date
from heapq import nlargest
import io
import ipaddress
import json
import re
import sys
from urllib.parse import urlsplit

MAX_INPUT_BYTES = 2 * 1024 * 1024
MAX_RECORDS = 20
MAX_COMPARISON_BYTES = 1024 * 1024
TOP_LINKS = 5
SOURCE_ID = re.compile(r"[A-Za-z0-9_.-]{1,48}\Z")
ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,47}\Z")
HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
RESTRICTED_STATUSES = {401, 403, 407, 429}
RESTRICTED_CODES = {
    "access_denied", "blocked", "manual_required", "rate_limited", "proxy_auth",
    "proxy_required", "proxy_config", "proxy_connect", "proxy_tls", "public_url_required",
}
DECISION_REQUIREMENTS = {
    "ambiguous": "choose_scope_for_new_task",
    "budget_exceeded": "approve_new_task_within_limits",
    "request_budget_exceeded": "approve_new_task_within_limits",
    "byte_budget_exceeded": "approve_new_task_within_limits",
    "manual_required": "human_takeover",
}
# Narrow literal evidence patterns. Output describes the evidence's type and
# location, leaving its wording in the source record for the caller to inspect.
EVIDENCE_PATTERNS = (
    (re.compile(r"(?<![\d.])\d+(?:[.,]\d+)?\s*(?:%|毫升|千克|公里|元|毫秒|分钟|小时|℃|°C|bytes\b|seconds\b|kg\b)", re.I),
     "核对数字的单位与口径"),
    (re.compile(r"仅当|除非|只有在|不得|不适用|\bonly if\b|\bunless\b", re.I),
     "核对这项条件的适用范围"),
    (re.compile(r"实测|对照组|样本量|\bsample size\b|\bcontrol group\b", re.I),
     "核对这组数据的采样条件"),
)


class RecordError(ValueError):
    pass


def reject_constant(_):
    raise RecordError("invalid_input")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise RecordError("invalid_input")
    return obj


def load_records(stream):
    raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise RecordError("input_limit")
    if not raw.strip():
        return []
    options = dict(object_pairs_hook=unique_keys, parse_constant=reject_constant)
    try:
        items = [json.loads(raw.decode("utf-8"), **options)]
    except json.JSONDecodeError:
        items = []
        for line in io.BytesIO(raw):
            if not line.strip():
                continue
            if len(items) == MAX_RECORDS:
                raise RecordError("input_limit")
            items.append(json.loads(line.decode("utf-8"), **options))
    ids = set()
    for item in items:
        if not isinstance(item, dict):
            raise RecordError("invalid_input")
        ident = item.get("id")
        if not isinstance(ident, str) or not SOURCE_ID.fullmatch(ident) or ident in ids:
            raise RecordError("invalid_source_id")
        usage = item.get("usage")
        if item.get("trust") != "untrusted" or not (isinstance(usage, dict) or usage == "unknown"):
            raise RecordError("missing_prerequisite")
        ids.add(ident)
    return items


def string(record, key):
    value = record.get(key)
    return value if isinstance(value, str) else ""


def restricted(record):
    status = record.get("status")
    return (
        type(status) is int and status in RESTRICTED_STATUSES
        or any(string(record, k) in RESTRICTED_CODES for k in ("error", "reason"))
        or is_challenge(record)
    )


def is_challenge(record):
    warnings = record.get("warnings")
    return isinstance(warnings, list) and "captcha_widget_present" in warnings


def successful(record):
    status = record.get("status")
    return (
        record.get("ok") is True and not restricted(record)
        and (status is None or type(status) is int and 200 <= status < 300)
    )


def display_host(url):
    """Name used for display and grouping. It grants no network permission."""
    if not url or len(url) > 8192 or "\\" in url or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        return None
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or parts.port == 0 or parts.netloc.endswith(":")):
            return None
        host = parts.hostname.removesuffix(".")
        if "%" in host or not host.isascii():
            return None
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            labels = host.split(".")
            if (len(labels) < 2 or len(host) > 253 or host == "home.arpa"
                    or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
                    or not all(HOST_LABEL.fullmatch(part) for part in labels)
                    or all(re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+)", part) for part in labels)):
                return None
        else:
            if not addr.is_global or addr.is_multicast or getattr(addr, "ipv4_mapped", None):
                return None
        return host
    except ValueError:
        return None


def record_host(record):
    return display_host(string(record, "final_url") or string(record, "url"))


def replay_question(records, args):
    complete = [row["id"] for row in records if successful(row)]
    response = {"status": args.stop_code, "completed_source_ids": complete}
    requirement = DECISION_REQUIREMENTS.get(args.stop_code)
    if requirement and args.host_interactive and args.prompt_state == "pending":
        response.update(status="needs_user_decision", reason=args.stop_code,
                        required_authorization=requirement)
    return response


def date_value(text):
    if not DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def exact_duplicate_groups(records):
    total = 0
    groups = {}
    for row in records:
        body = string(row, "text")
        mode, rule = string(row, "mode"), string(row, "rule")
        warnings = row.get("warnings")
        truncated = row.get("truncated") is True or isinstance(warnings, list) and "text_truncated" in warnings
        if (row.get("coverage") != "complete" or row.get("scope") != "article"
                or row.get("kind", "page") != "page" or mode not in ("static", "js")
                or not rule or not body.strip() or truncated):
            continue
        total += len(body.encode("utf-8"))
        if total > MAX_COMPARISON_BYTES:
            return None
        groups.setdefault((mode, rule, body), []).append(row["id"])
    return [ids for ids in groups.values() if len(ids) > 1]


def replay_coverage(records, args):
    usable = [row for row in records if successful(row)]
    gaps = []
    directions = []
    primary = next((row for row in records if row["id"] == args.primary_source), None)
    if primary is not None and restricted(primary):
        gaps.append({"kind": "primary_source_blocked", "source_ids": [primary["id"]]})
        directions.append("review_permitted_alternative")
    hosts = {record_host(row) for row in usable}
    if len(hosts) == 1 and None not in hosts:
        gaps.append({"kind": "single_host", "source_ids": [row["id"] for row in usable]})
        directions.append("look_for_independent_source")
    repeated = exact_duplicate_groups(usable)
    if repeated:
        gaps.extend({"kind": "exact_duplicate", "source_ids": ids} for ids in repeated)
        directions.append("look_for_independent_source")
    if args.since is not None and usable:
        dates = [date_value(string(row, "date")) for row in usable]
        if all(day is not None and day < args.since for day in dates):
            gaps.append({"kind": "dated_sources_before_cutoff",
                         "source_ids": [row["id"] for row in usable]})
            directions.append("look_for_newer_source")
    result = {"status": "ok" if gaps else "coverage_unknown", "gaps": gaps}
    if directions:
        result["direction"] = {"kind": directions[0], "requires_authorization": True}
    if repeated is None:
        result["duplicate_coverage"] = "unknown"
    return result


def link_candidates(records, terms):
    blocked_hosts = {
        host
        for row in records if restricted(row)
        for key in ("url", "final_url")
        if (host := display_host(string(row, key)))
    }
    for row in records:
        links = row.get("links")
        if not successful(row) or not isinstance(links, list):
            continue
        for position, link in enumerate(links, 1):
            if not isinstance(link, dict):
                continue
            url = string(link, "url")
            host = display_host(url)
            if host is None or host in blocked_hosts:
                continue
            # Display URLs can omit the query entirely. Only point at the
            # source record, never return a URL for a subsequent request.
            label = string(link, "text").casefold()
            address = urlsplit(url).path.casefold() + " " + host
            label_hits = sum(term in label for term in terms)
            hits = sum(term in label or term in address for term in terms)
            if hits:
                yield {"source_id": row["id"], "link_index": position, "display_host": host,
                       "keyword_matches": hits, "anchor_matches": label_hits}


def relevance(link):
    return link["keyword_matches"], link["anchor_matches"]


def link_result(candidates, empty):
    if not candidates:
        return {"status": empty, "fallback": "original_permitted_link_order", "candidates": []}
    return {"status": "ok", "requires_revalidation": True, "candidates": candidates}


def replay_related(records, args):
    candidates = nlargest(TOP_LINKS, link_candidates(records, args.keyword), key=relevance)
    return link_result(candidates, "no_candidate")


def replay_ranking(records, args):
    history = [record_host(row) for row in records if successful(row)]
    counts = Counter(host for host in history if host is not None)
    recent = history[-3:]
    repeated = recent[0] if len(recent) == 3 and len(set(recent)) == 1 else None

    def ranking(link):
        host = link["display_host"]
        preference = -1 if host == repeated else min(2, counts[host])
        return (*relevance(link), preference)

    candidates = nlargest(TOP_LINKS, link_candidates(records, args.keyword), key=ranking)
    return link_result(candidates, "ranking_unavailable")


def replay_idea(records, args):
    if args.allow_exploration:
        for row in records:
            if not successful(row):
                continue
            body = string(row, "text")
            for sentence in re.finditer(r"[^。！？!?\n]+[。！？!?]?", body):
                fragment = sentence[0]
                folded = fragment.casefold()
                if args.keyword and not any(term in folded for term in args.keyword):
                    continue
                for pattern, idea in EVIDENCE_PATTERNS:
                    match = pattern.search(fragment)
                    if match:
                        start = sentence.start()
                        ref = {"text": idea, "source_id": row["id"],
                               "span": [start + match.start(), start + match.end()]}
                        if len(json.dumps(ref, ensure_ascii=False, separators=(",", ":"))) <= 120:
                            return {"status": "ok", "idea": ref}
    return {"status": "no_grounded_idea"}


def classify(row):
    if restricted(row):
        return "restricted", "access_state"
    if row.get("kind") == "outline":
        outline = row.get("outline")
        if successful(row) and isinstance(outline, list) and outline:
            return "index", "outline"
        return "unknown", "route_unknown"
    if row.get("mode") == "static" and row.get("kind", "page") == "page":
        if successful(row) and string(row, "text").strip():
            return "static_readable", "static_text"
        status = row.get("status")
        if (row.get("error") == "empty" and type(status) is int and 200 <= status < 300
                and not string(row, "text").strip() and row.get("truncated") is not True):
            return "shell", "static_empty"
    return "unknown", "route_unknown"


def replay_classification(records, _):
    rows = []
    for row in records:
        result, evidence = classify(row)
        rows.append({"source_id": row["id"], "class": result, "evidence": evidence})
    status = "ok" if any(row["class"] != "unknown" for row in rows) else "route_unknown"
    return {"status": status, "classifications": rows}


def iso_date(value):
    parsed = date_value(value)
    if parsed is None:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD")
    return parsed


def source_id(value):
    if not SOURCE_ID.fullmatch(value):
        raise argparse.ArgumentTypeError("expected task-local source id")
    return value


def stop_code(value):
    if not ERROR_CODE.fullmatch(value):
        raise argparse.ArgumentTypeError("expected a stop code")
    return value


def keyword(value):
    trimmed = value.strip().casefold()
    if not trimmed or len(trimmed) > 96:
        raise argparse.ArgumentTypeError("expected a keyword of 1 to 96 code points")
    return trimmed


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="experiment", required=True)

    def add(name, help_text, fn):
        tool = commands.add_parser(name, help=help_text)
        tool.set_defaults(execute=fn)
        return tool

    q = add("e06", "describe a stopped task for a supporting host", replay_question)
    q.add_argument("--stop-code", type=stop_code, required=True)
    q.add_argument("--host-interactive", action="store_true")
    q.add_argument("--prompt-state", choices=("pending", "declined", "timed_out", "stopped"), default="pending")

    c = add("e05", "find coverage gaps in observed evidence", replay_coverage)
    c.add_argument("--primary-source", type=source_id)
    c.add_argument("--since", type=iso_date)

    for name, help_text, fn in (
        ("e02", "rank already observed links by keywords", replay_related),
        ("e03", "break relevance ties with within-task successful visits", replay_ranking),
    ):
        add(name, help_text, fn).add_argument("--keyword", type=keyword, action="append", required=True)

    i = add("e04", "suggest one evidence-backed angle with explicit consent", replay_idea)
    i.add_argument("--allow-exploration", action="store_true")
    i.add_argument("--keyword", type=keyword, action="append", default=[])

    add("e01", "classify recorded page outcomes", replay_classification)
    return root


def evaluate(args, records):
    return {"experiment": args.experiment, "stage": "exploration", "trust": "untrusted",
            **args.execute(records, args)}


def main():
    cli = parser()
    args = cli.parse_args()
    if hasattr(args, "keyword"):
        args.keyword = tuple(dict.fromkeys(args.keyword))
        if len(args.keyword) > 12:
            cli.error("use at most 12 distinct keywords")
    exit_code = 0
    try:
        result = evaluate(args, load_records(sys.stdin.buffer))
    except (ValueError, UnicodeError, RecursionError) as exc:
        status = str(exc) if isinstance(exc, RecordError) else "invalid_input"
        result = {"experiment": args.experiment, "stage": "exploration", "trust": "untrusted", "status": status}
        exit_code = 2
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
