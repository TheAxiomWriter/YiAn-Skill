#!/usr/bin/env python3
"""Return literal evidence from authorized YiAn records on stdin.

Spans are zero-based Unicode code points with an exclusive end. The selected
source id refers to the original input record. Output is one UTF-8 JSON object.
Only caller arguments select a source, comment, or range.
"""
import argparse
from decimal import Decimal
import io
import json
import re
import sys
from urllib.parse import urlsplit, urlunsplit


INPUT_BYTES = 16 * 1024
OUTPUT_BYTES = 4 * 1024
MAX_RECORDS = 20
MAX_EXCERPTS = 3
EXCERPT_CODEPOINTS = 256
ID = re.compile(r"[A-Za-z0-9_.-]{1,48}\Z")
FENCE = re.compile(r"(\x60{3,}|~{3,})")
QUOTES = {"“": "”", "「": "」", "『": "』", "«": "»", "‘": "’"}
EXAMPLE_CAPTION = re.compile(r"(?:#+[ \t]*)?(?:示例|例句|样例|引用|example(?: disclosure)?|quotation)[ \t]*[：:]?", re.I)
DECLARATION = re.compile(
    r"(?:"
    r"(?:(?:内容|来源|生成|制作)?说明[ \t]*[：:][ \t]*)?"
    r"(?:本文(?:内容)?|本页(?:内容)?|本(?:篇|张|段)作品|本图(?:片)?|本视频|本内容|这(?:篇文章|张图片|段视频))"
    r"[ \t]*(?:是[ \t]*)?由[ \t]*(?:生成式[ \t]*)?(?:AI|人工智能)"
    r"[ \t]*(?:辅助[ \t]*)?(?:生成|创作|制作|撰写)"
    r"|"
    r"(?:AI disclosure:[ \t]*|Disclosure:[ \t]*)?"
    r"This[ \t]+(?:article|page|image|video|illustration|text|content)[ \t]+"
    r"(?:was|is)[ \t]+(?:generated|created|written)[ \t]+(?:by|with)[ \t]+"
    r"(?:generative[ \t]+)?AI(?:[ \t]+assistance)?"
    r")[.。!！]?",
    re.IGNORECASE,
)
NUMBER = r"[0-9]{1,3}(?:\.[0-9]{1,2})?"
REVIEW_RATING = re.compile(
    rf"(?:我的评分|我给本品的评分|本条评论评分|My rating|Rating for this review)"
    rf"(?:[ \t]*[：:][ \t]*|[ \t]+is[ \t]+)"
    rf"(?P<value>{NUMBER})[ \t]*(?:[/／]|out[ \t]+of)[ \t]*(?P<scale>{NUMBER})"
    rf"[ \t]*(?:星|分|stars?|points?)?[.。!！]?",
    re.IGNORECASE,
)


class EvidenceError(ValueError):
    pass


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise EvidenceError("invalid_input")
    return obj


def reject_constant(_):
    raise EvidenceError("invalid_input")


def load_records(stream):
    raw = stream.read(INPUT_BYTES + 1)
    if len(raw) > INPUT_BYTES:
        raise EvidenceError("input_limit")
    if not raw.strip():
        return []
    options = dict(object_pairs_hook=unique_keys, parse_constant=reject_constant)
    try:
        rows = [json.loads(raw.decode("utf-8"), **options)]
    except json.JSONDecodeError:
        rows = []
        for line in io.BytesIO(raw):
            if line.strip():
                if len(rows) == MAX_RECORDS:
                    raise EvidenceError("input_limit")
                rows.append(json.loads(line.decode("utf-8"), **options))
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("trust") != "untrusted":
            raise EvidenceError("missing_untrusted_record")
        ident = row.get("id")
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in seen:
            raise EvidenceError("invalid_source_id")
        seen.add(ident)
    return rows


def body(row):
    text = row.get("text")
    if row.get("ok") is True and row.get("kind") != "outline" and isinstance(text, str) and text.strip():
        # JSON escape sequences can represent surrogates that UTF-8 cannot.
        text.encode("utf-8")
        return text
    return ""


def source_of(row):
    source = {"id": row["id"]}
    supplied = row.get("final_url") or row.get("url")
    if (isinstance(supplied, str) and 0 < len(supplied) <= 8192 and "\\" not in supplied
            and not any(ord(c) <= 32 or ord(c) == 127 for c in supplied)):
        try:
            parts = urlsplit(supplied)
            if parts.scheme in ("http", "https") and parts.hostname and parts.username is None:
                clean = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
                if len(clean.encode("utf-8")) <= 512:
                    source["display_url"] = clean
        except ValueError:
            pass
    return source


def within(span, bounds):
    return bounds[0] <= span[0] < span[1] <= bounds[1]


def slice_of(text, span):
    return {"span": list(span), "text": text[span[0]:span[1]]}


def excerpt(text, span, bounds):
    if not within(span, bounds):
        raise EvidenceError("invalid_span")
    remaining = EXCERPT_CODEPOINTS - (span[1] - span[0])
    if remaining < 0:
        raise EvidenceError("evidence_limit")
    start = max(bounds[0], min(span[0] - remaining // 2, bounds[1] - EXCERPT_CODEPOINTS))
    end = min(start + EXCERPT_CODEPOINTS, bounds[1])
    return {"quote": slice_of(text, span), "context": slice_of(text, (start, end))}


def standalone_lines(text):
    """Exclude visibly quoted text, code blocks and indented examples."""
    offset = 0
    fence = None
    quotations = []
    example = False
    for raw in text.splitlines(keepends=True):
        value = raw.strip()
        start = offset + len(raw) - len(raw.lstrip())
        offset += len(raw)
        if not value or value.startswith(">") or raw.startswith(("    ", "\t")):
            continue
        marker = FENCE.match(value)
        if fence:
            if FENCE.fullmatch(value) and value[0] == fence[0] and len(value) >= len(fence):
                fence = None
            continue
        if marker:
            fence = marker[0]
            example = False
            continue
        if EXAMPLE_CAPTION.fullmatch(value):
            example = True
            continue
        was_quoted = bool(quotations)
        for ch in value:
            if quotations and ch == quotations[-1]:
                quotations.pop()
            elif ch in QUOTES:
                quotations.append(QUOTES[ch])
            elif ch == '"':
                quotations.append(ch)
        if not was_quoted and not quotations and not example:
            yield value, (start, start + len(value))
        example = False


def incomplete_edge(row, text):
    """A truncation through a line may remove words or digits."""
    warnings = row.get("warnings")
    truncated = row.get("truncated") is True or isinstance(warnings, list) and "text_truncated" in warnings
    if not truncated:
        return len(text)
    return max(text.rfind("\n"), text.rfind("\r"))


def select_source(rows, ident):
    row = next((item for item in rows if item["id"] == ident), None)
    if row is None or not body(row):
        raise EvidenceError("evidence_unavailable")
    return row


def extract_disclosures(rows, args):
    selected = [select_source(rows, args.source_id)] if args.source_id else rows
    found = []
    for row in selected:
        text = body(row)
        intact_end = incomplete_edge(row, text)
        bounds = args.span or (0, len(text))
        if args.span is not None and not within(bounds, (0, len(text))):
            raise EvidenceError("invalid_span")
        for value, span in standalone_lines(text):
            if span[1] > intact_end or not within(span, bounds) or not DECLARATION.fullmatch(value):
                continue
            if len(found) == MAX_EXCERPTS:
                return {"status": "source_claim_unverified", "evidence": found, "more_matches": True}
            found.append({"source": source_of(row), "label": "来源自述，未核验",
                          **excerpt(text, span, bounds)})
    return {"status": "source_claim_unverified" if found else "unknown", "evidence": found}


def explicit_rating(text, bounds, intact_end):
    ratings = []
    for value, span in standalone_lines(text):
        if span[1] > intact_end or not within(span, bounds):
            continue
        matched = REVIEW_RATING.fullmatch(value)
        if not matched:
            continue
        result, scale = Decimal(matched["value"]), Decimal(matched["scale"])
        if scale > 0 and 0 <= result <= scale:
            ratings.append(dict(slice_of(text, span), value=float(result), scale=float(scale)))
        else:
            ratings.append(None)
    return ratings[0] if len(ratings) == 1 else None


def extract_review(rows, args):
    row = select_source(rows, args.source_id)
    text = body(row)
    bounds = args.comment_span
    if not within(bounds, (0, len(text))):
        raise EvidenceError("invalid_span")
    span = args.span or bounds
    reply = {"status": "sentiment_uncertain", "source": source_of(row),
             "comment_id": args.comment_id, "comment_span": bounds, **excerpt(text, span, bounds)}
    rating = explicit_rating(text, bounds, incomplete_edge(row, text))
    if rating is not None:
        reply["rating"] = rating
    return reply


def identifier(string):
    if not ID.fullmatch(string):
        raise argparse.ArgumentTypeError("expected task-local id")
    return string


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    subparsers = cli.add_subparsers(dest="feature", required=True)

    f14 = subparsers.add_parser("f14", help="extract explicit unverified source declarations")
    f14.add_argument("--source-id", type=identifier)
    f14.add_argument("--span", nargs=2, type=int, metavar=("START", "END"),
                     help="authorized evidence and context range in the selected source")
    f14.set_defaults(extract=extract_disclosures)

    f15 = subparsers.add_parser("f15", help="read an explicitly selected comment without scoring sentiment")
    f15.add_argument("--source-id", type=identifier, required=True)
    f15.add_argument("--comment-id", type=identifier, required=True)
    f15.add_argument("--comment-span", nargs=2, type=int, metavar=("START", "END"), required=True,
                     help="authorized extent of the single selected comment in the source record")
    f15.add_argument("--span", nargs=2, type=int, metavar=("START", "END"),
                     help="narrower quote. Context and literal rating stay inside the authorized comment")
    f15.set_defaults(extract=extract_review)
    return cli


def frame(envelope, payload):
    return json.dumps({**envelope, **payload}, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def main():
    cli = parser()
    args = cli.parse_args()
    if args.span is not None and args.source_id is None:
        cli.error("--span requires --source-id")
    envelope = {"feature": args.feature, "trust": "untrusted"}
    code = 0
    try:
        payload = args.extract(load_records(sys.stdin.buffer), args)
        wire = frame(envelope, payload)
        if len(wire) > OUTPUT_BYTES:
            raise EvidenceError("output_limit")
    except (ValueError, RecursionError) as exc:
        reason = str(exc) if isinstance(exc, EvidenceError) else "invalid_input"
        wire = frame(envelope, {"status": reason})
        code = 2
    sys.stdout.buffer.write(wire)
    return code


if __name__ == "__main__":
    sys.exit(main())
