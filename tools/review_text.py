#!/usr/bin/env python3
"""Review authorized YiAn records on stdin. All operations are explicit and local."""

import argparse
from collections import Counter
from difflib import SequenceMatcher
import hashlib
from itertools import combinations
import json
import math
import re
import sys
from urllib.parse import urlsplit


MAX_INPUT_BYTES = 2 << 20
MAX_BODY_BYTES = 1 << 20
MAX_RECORDS = 20
MAX_RESTORED_BYTES = MAX_INPUT_BYTES + 1024

MAX_DIFF_LINES = 512
MAX_DIFF_CELLS = 200_000

SIM_MIN_CHARS = 32
SIM_MAX_CHARS = 2048
SIM_SHINGLE_WIDTH = 4
SIM_MIN_SHINGLES = 12
MAX_SIM_ALIGN_CELLS = 5_000_000
MAX_MATCH_RANGES = 6
MAX_DIFFERENT_SENTENCES = 8
SENTENCE_END = re.compile(r"[。！？；!?\n]+|\.(?=\s|$)")


class InputError(Exception):
    """A stable input error label."""


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")


def serialized_size(value):
    return len(json_bytes(value))


def sha256(body):
    return hashlib.sha256(body).hexdigest()


def unique_fields(items):
    result = {}
    for name, value in items:
        if name in result:
            raise InputError("duplicate_json_field")
        result[name] = value
    return result


def invalid_constant(_token):
    raise InputError("invalid_json_number")


def parse_integer(token):
    # Avoid unbounded decimal conversion on Python versions without its default cap.
    if len(token) > 4096:
        raise InputError("invalid_json_number")
    return int(token)


def load_json(text):
    return json.loads(text, object_pairs_hook=unique_fields, parse_constant=invalid_constant,
                      parse_int=parse_integer)


def validate_records(records):
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise InputError("invalid_record_count")
    ids = set()
    for record in records:
        if not isinstance(record, dict):
            raise InputError("invalid_record")
        identifier = record.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in ids:
            raise InputError("missing_or_duplicate_id")
        ids.add(identifier)
    return records


def load_records(source):
    try:
        value = load_json(source)
    except json.JSONDecodeError:
        value = []
        for line in source.split("\n"):
            if line.strip():
                if len(value) == MAX_RECORDS:
                    raise InputError("invalid_record_count")
                value.append(load_json(line))
    if isinstance(value, dict):
        value = [value]
    records = validate_records(value)
    # Reject lone surrogate escapes or non-finite numbers before using metadata.
    json_bytes(records)
    return records


def comparison_key(record):
    mode, rule = record.get("mode"), record.get("rule")
    if (
        record.get("ok") is not True
        or record.get("coverage") != "complete"
        or record.get("scope") != "article"
        or mode not in ("static", "js")
        or not isinstance(rule, str)
        or not rule.strip()
        or rule == "unknown"
        or not isinstance(record.get("text"), str)
        or not record["text"].strip()
        or record.get("kind") not in (None, "article", "page")
        or record.get("truncated") not in (None, False)
        or record.get("outline_truncated") not in (None, False)
    ):
        return None
    status = record.get("status")
    if status is not None and (type(status) is not int or not 200 <= status < 300):
        return None
    warnings = record.get("warnings", [])
    if not isinstance(warnings, list):
        return None
    if "text_truncated" in warnings or (mode == "js" and warnings):
        return None
    return mode, rule, record["scope"]


def eligible_bodies(records):
    bodies = {}
    total = 0
    for record in records:
        key = comparison_key(record)
        if key is None:
            continue
        body = record["text"].encode("utf-8")
        total += len(body)
        if total > MAX_BODY_BYTES:
            return None
        bodies[record["id"]] = (key, body)
    return bodies


# F19: display references scoped to the records supplied in this call.

def expanded_result(records):
    return {"status": "expanded", "records": records}


def dedup_skipped(records, reason, **details):
    return {"status": "dedup_skipped", "records": records, "reason": reason, **details}


def dedup(records):
    bodies = eligible_bodies(records)
    if bodies is None:
        return dedup_skipped(records, "comparison_budget")
    candidates = {}
    view = []
    refs = []
    for record in records:
        name = record["id"]
        if name not in bodies:
            view.append(record)
            continue
        key, body = bodies[name]
        fingerprint = sha256(body)
        examples = candidates.setdefault((key, len(body), fingerprint), [])
        first = next((identifier for identifier in examples if bodies[identifier][1] == body), None)
        if first is None:
            examples.append(name)
            view.append(record)
        else:
            stripped = dict(record)
            del stripped["text"]
            view.append(stripped)
            refs.append({"id": name, "body_from": first, "utf8_bytes": len(body), "sha256": fingerprint})

    if not refs:
        return dedup_skipped(records, "no_equal_complete_body")

    # Compare against the actual serialization returned by expanding this view.
    unfolded_bytes = serialized_size(expanded_result(records))
    if unfolded_bytes > MAX_RESTORED_BYTES:
        return dedup_skipped(records, "view_budget")
    result = {
        "status": "dedup_folded", "records": view, "body_refs": refs,
        "unfolded_bytes": unfolded_bytes, "output_bytes": 0,
    }
    while True:
        output_size = serialized_size(result)
        if output_size == result["output_bytes"]:
            break
        result["output_bytes"] = output_size
    if output_size > MAX_INPUT_BYTES:
        return dedup_skipped(records, "view_budget")
    if output_size >= unfolded_bytes:
        return dedup_skipped(records, "no_net_savings", unfolded_bytes=unfolded_bytes,
                             candidate_bytes=output_size, candidate_net_bytes=unfolded_bytes - output_size)
    return result


def expand(view, identifier=None):
    if not isinstance(view, dict):
        raise InputError("invalid_dedup_view")
    status = view.get("status")
    if status not in ("dedup_folded", "dedup_skipped", "expanded"):
        raise InputError("invalid_dedup_view")
    records = validate_records(view.get("records"))
    indices = {row["id"]: index for index, row in enumerate(records)}
    missing = {"status": "reference_missing"}
    if identifier is not None and identifier not in indices:
        return missing
    if status != "dedup_folded":
        return expanded_result(records if identifier is None else [records[indices[identifier]]])

    refs = view.get("body_refs")
    if not isinstance(refs, list) or not 1 <= len(refs) < len(records):
        return missing
    bodies = eligible_bodies(records)
    if bodies is None:
        return missing
    total = sum(len(body) for _key, body in bodies.values())
    restored = records[:]
    filled = set()
    for ref in refs:
        if not isinstance(ref, dict):
            return missing
        name, source = ref.get("id"), ref.get("body_from")
        if (
            not isinstance(name, str) or not isinstance(source, str)
            or name not in indices or source not in bodies or name in filled
            or indices[source] >= indices[name] or "text" in records[indices[name]]
        ):
            return missing
        key, body = bodies[source]
        linked = dict(records[indices[name]], text=records[indices[source]]["text"])
        if (
            comparison_key(linked) != key or type(ref.get("utf8_bytes")) is not int
            or ref["utf8_bytes"] != len(body) or ref.get("sha256") != sha256(body)
        ):
            return missing
        total += len(body)
        if total > MAX_BODY_BYTES:
            return missing
        restored[indices[name]] = linked
        filled.add(name)
    expanded = expanded_result(restored)
    if (
        type(view.get("unfolded_bytes")) is not int or serialized_size(expanded) != view["unfolded_bytes"]
        or view["unfolded_bytes"] > MAX_RESTORED_BYTES
    ):
        return missing
    if identifier is None:
        return expanded
    return expanded_result([restored[indices[identifier]]])


# F17: a caller-attested resource and an explicitly selected version pair.

def resource_address(value):
    if not isinstance(value, str) or "\\" in value or any(ord(c) <= 32 for c in value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
            return None
        port = url.port
        if port == 0:
            return None
        return url.scheme, url.hostname.lower().rstrip("."), port or (443 if url.scheme == "https" else 80), url.path or "/", url.query
    except ValueError:
        return None


def same_address(left, right):
    address = resource_address(left)
    return address is not None and address == resource_address(right)


def same_resource_addresses(before, after):
    if not same_address(before.get("url"), after.get("url")):
        return False
    left, right = before.get("final_url"), after.get("final_url")
    return (left is None and right is None) or same_address(left, right)


def line_count(text):
    return text.count("\n") + int(not text.endswith("\n"))


def lines_with_offsets(text):
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    return lines, offsets


def anchored_replacement(old, new, old_counts, new_counts, old_index, new_index):
    former, latter = old[old_index], new[new_index]
    if old_counts[former] != 1 or new_counts[latter] != 1 or former in new_counts or latter in old_counts:
        return False

    def unique_anchor(a, b):
        return (
            0 <= a < len(old) and 0 <= b < len(new)
            and old[a] == new[b] and old_counts[old[a]] == 1 and new_counts[new[b]] == 1
        )

    left = (old_index == new_index == 0) or unique_anchor(old_index - 1, new_index - 1)
    right = (
        (old_index == len(old) - 1 and new_index == len(new) - 1)
        or unique_anchor(old_index + 1, new_index + 1)
    )
    return left and right


def diff(records, old_id, new_id, confirmed):
    names = {record["id"]: record for record in records}
    result = {"old_id": old_id, "new_id": new_id, "records": records, "coordinates": "unicode_code_points"}
    if old_id not in names or new_id not in names:
        return dict(result, status="baseline_missing")
    before, after = names[old_id], names[new_id]
    key = comparison_key(before)
    if (
        old_id == new_id or not confirmed or key is None or key != comparison_key(after)
        or not same_resource_addresses(before, after)
    ):
        return dict(result, status="incomparable")

    old_body, new_body = before["text"], after["text"]
    old_size, new_size = line_count(old_body), line_count(new_body)
    if (
        len(old_body.encode("utf-8")) + len(new_body.encode("utf-8")) > MAX_BODY_BYTES
        or max(old_size, new_size) > MAX_DIFF_LINES or old_size * new_size > MAX_DIFF_CELLS
    ):
        return dict(result, status="diff_incomplete", reason="comparison_budget")

    old, old_offsets = lines_with_offsets(old_body)
    new, new_offsets = lines_with_offsets(new_body)
    old_counts, new_counts = Counter(old), Counter(new)
    changes = []
    counts = {"added_lines": 0, "removed_lines": 0, "changed_lines": 0}

    def add(kind, a, b, c, d):
        changes.append({
            "op": kind, "old": [old_offsets[a], old_offsets[b]],
            "new": [new_offsets[c], new_offsets[d]],
        })
        if kind == "removed":
            counts["removed_lines"] += b - a
        elif kind == "added":
            counts["added_lines"] += d - c
        else:
            counts["changed_lines"] += 1

    for tag, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace" and b - a == d - c == 1 and anchored_replacement(old, new, old_counts, new_counts, a, c):
            add("changed", a, b, c, d)
        else:
            if a < b:
                add("removed", a, b, c, c)
            if c < d:
                add("added", b, b, c, d)
    return dict(result, status="diff_ready", has_changes=bool(changes), changes=changes, **counts)


# F13: lexical overlap. Original records are returned as supplied.

def shingles(text):
    return {text[i:i + SIM_SHINGLE_WIDTH] for i in range(len(text) - SIM_SHINGLE_WIDTH + 1)}


def sentence_ranges(text):
    start = 0
    for match in SENTENCE_END.finditer(text):
        end = match.end()
        if text[start:end].strip():
            yield start, end
        start = end
    if text[start:].strip():
        yield start, len(text)


def unmatched_sentences(text, matched):
    blocks = iter(matched)
    block = next(blocks, None)
    count = 0
    result = []
    for start, end in sentence_ranges(text):
        while block is not None and block[1] <= start:
            block = next(blocks, None)
        if block is None or block[0] > start or block[1] < end:
            count += 1
            if len(result) < MAX_DIFFERENT_SENTENCES:
                result.append([start, end])
    return {"count": count, "ranges": result, "truncated": count > len(result)}


def overlap_evidence(left, right):
    blocks = [block for block in SequenceMatcher(None, left, right, autojunk=False).get_matching_blocks() if block.size]
    ranked = sorted((block for block in blocks if block.size >= SIM_SHINGLE_WIDTH),
                    key=lambda block: (-block.size, block.a, block.b))
    chosen = sorted(ranked[:MAX_MATCH_RANGES], key=lambda block: (block.a, block.b))
    return {
        "matches": [{"left": [block.a, block.a + block.size], "right": [block.b, block.b + block.size]} for block in chosen],
        "more_matching_ranges": len(ranked) > len(chosen),
        "different_sentences": {
            "left": unmatched_sentences(left, ((block.a, block.a + block.size) for block in blocks)),
            "right": unmatched_sentences(right, ((block.b, block.b + block.size) for block in blocks)),
        },
    }


def similarity(records, left_id=None, right_id=None, threshold=0.85):
    result = {
        "records": records, "coordinates": "unicode_code_points",
        "method": "dice_on_distinct_four_code_point_shingles",
        "meaning": "lexical_overlap_only", "threshold": threshold,
    }
    if (left_id is None) != (right_id is None):
        raise InputError("both_similarity_ids_required")
    if left_id is not None:
        names = {record["id"]: record for record in records}
        if left_id == right_id or left_id not in names or right_id not in names:
            return dict(result, status="similarity_unknown", reason="pair_missing", pairs=[])
        selected = [names[left_id], names[right_id]]
    else:
        selected = records
    if len(selected) < 2:
        return dict(result, status="similarity_unknown", reason="pair_missing", pairs=[])

    bodies = eligible_bodies(selected)
    if bodies is None:
        return dict(result, status="similarity_unknown", reason="comparison_budget", pairs=[])
    features = {}
    for record in selected:
        name = record["id"]
        if name in bodies and SIM_MIN_CHARS <= len(record["text"]) <= SIM_MAX_CHARS:
            material = shingles(record["text"])
            if len(material) >= SIM_MIN_SHINGLES:
                features[name] = material

    pairs, pending = [], []
    work_cells = 0
    for left, right in combinations(selected, 2):
        a, b = left["id"], right["id"]
        pair = {"left_id": a, "right_id": b}
        pairs.append(pair)
        if a not in bodies or b not in bodies or bodies[a][0] != bodies[b][0]:
            pair.update(status="similarity_unknown", reason="incomparable")
        elif a not in features or b not in features:
            pair.update(status="similarity_unknown", reason="short_input_or_comparison_budget")
        elif bodies[a][1] == bodies[b][1]:
            pair.update(status="exact_body")
        else:
            one, two = features[a], features[b]
            intersection = len(one & two)
            score = 2 * intersection / (len(one) + len(two))
            pair["score"] = score
            if score < threshold:
                pair.update(status="below_threshold")
            else:
                x, y = left["text"], right["text"]
                work_cells += len(x) * len(y)
                pending.append((pair, x, y))
    if work_cells > MAX_SIM_ALIGN_CELLS:
        return dict(result, status="similarity_unknown", reason="comparison_budget", pairs=[])
    for pair, x, y in pending:
        evidence = overlap_evidence(x, y)
        if evidence["matches"]:
            pair.update(status="similarity_suggestion", **evidence)
        else:
            pair.update(status="similarity_unknown", reason="no_contiguous_evidence")
    status = "similarity_unknown" if all(pair["status"] == "similarity_unknown" for pair in pairs) else "similarity_review"
    return dict(result, status=status, pairs=pairs)


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise InputError("invalid_arguments")


def main(argv=None):
    parser = Parser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("dedup", help="fold equal bytes of complete article bodies")
    restore = sub.add_parser("expand", help="restore bodies from a supplied dedup view")
    restore.add_argument("--id", help="return only the selected original record")
    changes = sub.add_parser("diff", help="compare the selected pair with line ranges")
    changes.add_argument("--old", required=True, metavar="ID")
    changes.add_argument("--new", required=True, metavar="ID")
    changes.add_argument("--same-resource", action="store_true", help="caller attests both IDs refer to the same resource")
    suggest = sub.add_parser("similarity", help="show lexical-overlap evidence for short articles")
    suggest.add_argument("--left", metavar="ID")
    suggest.add_argument("--right", metavar="ID")
    suggest.add_argument("--threshold", default=0.85, type=float, help="experimental lexical overlap threshold")
    try:
        opt = parser.parse_args(argv)
        raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(raw) > MAX_INPUT_BYTES:
            raise InputError("input_budget")
        source = raw.decode("utf-8")
        if opt.command == "expand":
            result = expand(load_json(source), opt.id)
        else:
            records = load_records(source)
            if opt.command == "dedup":
                result = dedup(records)
            elif opt.command == "diff":
                result = diff(records, opt.old, opt.new, opt.same_resource)
            else:
                if not math.isfinite(opt.threshold) or not 0 < opt.threshold <= 1:
                    raise InputError("invalid_threshold")
                result = similarity(records, opt.left, opt.right, opt.threshold)
        payload = json_bytes(result)
        code = 1 if result["status"] == "reference_missing" else 0
    except InputError as exc:
        payload, code = json_bytes({"status": str(exc)}), 2
    except (UnicodeError, ValueError, RecursionError):
        payload, code = json_bytes({"status": "invalid_input"}), 2
    sys.stdout.buffer.write(payload)
    return code


if __name__ == "__main__":
    sys.exit(main())
