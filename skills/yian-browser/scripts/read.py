#!/usr/bin/env python3
"""Read explicit public URLs through YiAn. No installation, login or shell evaluation."""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
from urllib.parse import quote, urlsplit, urlunsplit

VERSION = "0.2.1"
DIGEST = "d75a766e3e601079f9107c6809a2bca34999e9bb8879835a17bd5862624eaff2"
MAX_PAGES = 20
MAX_URL = 8192
MAX_EXCERPT = 256
STOP = {"manual_required", "access_denied", "rate_limited"}
PROXY_STOP = {"proxy_auth", "proxy_config", "proxy_connect", "proxy_tls", "proxy_required"}
# Keep the engine's special-use exclusions even on older Python releases.
SPECIAL = tuple(map(ipaddress.ip_network, (
    "0.0.0.0/8", "100.64.0.0/10", "192.0.0.0/24", "192.0.2.0/24",
    "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "240.0.0.0/4",
    "168.63.129.16/32", "192.88.99.0/24", "2001:db8::/32", "2001::/32",
    "2002::/16", "64:ff9b::/96", "::/96", "fec0::/10", "64:ff9b:1::/48",
    "100::/64", "2001:2::/48", "2001:10::/28", "2001:20::/28", "::ffff:0:0:0/96",
)))
DETAILS = {
    "invalid CSS selector": "selector_invalid",
    "selector did not match": "selector_not_found",
    "request budget exhausted": "request_budget_exceeded",
    "byte budget exhausted": "byte_budget_exceeded",
    "response exceeds byte budget": "byte_budget_exceeded",
    "redirect limit exceeded": "redirect_limit",
    "redirect refused": "redirect_refused",
    "cross-origin redirect refused": "cross_origin_redirect",
    "CSP present: use static mode": "csp_blocked",
    "HTTPS downgrade refused": "https_downgrade",
}


class Problem(Exception):
    """A safe error label, never a command line or a raw URL."""


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), flush=True)


def output(row, fmt):
    if fmt == "jsonl":
        emit(row)
        return
    # Human-readable exports are derived from this same checked read.
    # Indent untrusted text so it stays literal in rendered Markdown.
    index = row["index"]
    prefix = "## " if fmt == "md" else ""
    print(f"{prefix}Page {index}\n")
    indent = "    " if fmt == "md" else ""
    def literal(value):
        for line in value.splitlines():
            print(indent + re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", line))
    literal(row.get("final_url", row["url"]))
    if not row["ok"]:
        literal("ERROR " + row["error"] + " " + row.get("reason", row.get("detail", "")))
    else:
        literal(row["title"])
        literal(row["text"])
        if "match_excerpt" in row:
            literal(f"[match at code point {row['match_offset']}]")
            literal(row["match_excerpt"])
            if row.get("match_truncated"):
                literal("[match truncated]")
        for link in row.get("links", []):
            literal(link["text"] + " " + link["url"])
        if row["truncated"]:
            literal("[truncated]")
    for warning in row.get("warnings", []):
        literal("WARNING " + warning)
    print(flush=True)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(131072), b""):
            h.update(chunk)
    return h.hexdigest()


def muse_adapter():
    root = Path(__file__).resolve().parents[1]
    return root.name == "yian_browser" and (root / "skill.yaml").is_file()


def home_bin(muse=None):
    if muse is None:
        muse = muse_adapter()
    if muse:
        return Path.home() / "workspace" / "tools" / "yian-skill" / VERSION / "yian"
    return Path.home() / ".local" / "share" / "yian-skill" / VERSION / "yian"


def locate():
    if platform.system() != "Linux" or platform.machine() not in {"amd64", "x86_64"}:
        raise Problem("linux_amd64_required")
    override = os.getenv("YIAN_BIN")
    if override:
        candidate = Path(override)
        if not candidate.is_absolute():
            raise Problem("absolute_binary_path_required")
        options = [candidate]
    else:
        options = [home_bin()]
        options.extend(Path(d) / "yian" for d in os.get_exec_path() if Path(d).is_absolute())
    for path in options:
        if not path.is_file():
            continue
        if not os.access(path, os.X_OK):
            raise Problem("binary_not_executable")
        if path.stat().st_size != 17051772 or digest(path) != DIGEST:
            raise Problem("binary_mismatch")
        return str(path.resolve(strict=True))
    raise Problem("binary_missing")


def invoke(binary, args, seconds):
    try:
        result = subprocess.run(
            [binary, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=seconds, check=False,
        )
    except subprocess.TimeoutExpired:
        raise Problem("runner_timeout") from None
    except OSError:
        raise Problem("binary_start") from None
    if result.returncode not in (0, 1):
        raise Problem("cli_usage" if result.returncode == 2 else "cli_crash")
    try:
        obj = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise Problem("cli_output") from None
    if not isinstance(obj, dict):
        raise Problem("cli_output")
    if "--config" not in args and obj.get("ok") is not (result.returncode == 0):
        raise Problem("cli_output")
    return obj


def normalize(raw):
    if (not raw or len(raw.encode()) > MAX_URL or "\\" in raw
            or re.search(r"[\x00-\x20\x7f]", raw)):
        raise Problem("invalid_url")
    try:
        url = urlsplit(raw)
        host, port = url.hostname, url.port
        if url.scheme not in ("http", "https") or not host or url.username is not None:
            raise Problem("invalid_url")
        if "%" in host or port == 0 or url.netloc.endswith(":"):
            raise Problem("invalid_url")
        if host.endswith("."):
            host = host[:-1]
        if not host.isascii():
            raise Problem("use_ascii_hostname")
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            pieces = host.split(".")
            if (len(pieces) < 2 or len(host) > 253
                    or host == "home.arpa"
                    or host.endswith((".localhost", ".internal", ".local", ".home.arpa"))
                    or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p)
                           for p in pieces)
                    or all(re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", p) for p in pieces)):
                raise Problem("public_url_required")
            authority = host
        else:
            if (not ip.is_global or ip.is_multicast or ip.is_reserved
                    or getattr(ip, "ipv4_mapped", None) or any(ip in net for net in SPECIAL)):
                raise Problem("public_url_required")
            authority = f"[{ip}]" if ip.version == 6 else str(ip)
        if port and port != (443 if url.scheme == "https" else 80):
            authority += f":{port}"
        safe = "/:@!$&'()*+,;=-._~%"
        clean = urlunsplit((url.scheme, authority, quote(url.path or "/", safe=safe),
                            quote(url.query, safe=safe + "?"), ""))
        if len(clean.encode()) > MAX_URL:
            raise Problem("invalid_url")
        return clean, host
    except (ValueError, UnicodeError):
        raise Problem("invalid_url") from None


def source(url):
    return url.split("?", 1)[0].split("#", 1)[0]


def failure(code, url=None):
    result = {"ok": False, "error": code}
    if url:
        result["url"] = source(url)
    return result


def read_page(binary, opt, url, remaining):
    common = ["--format", "json", "--profile", opt.profile, "-j", "1"]
    if opt.require_proxy:
        common.append("--require-proxy")
    if opt.links:
        common.append("--links")
    for name, value in (("--select", opt.select), ("--expect", opt.expect)):
        if value:
            common.extend([name, value])

    def request(mode):
        left = remaining()
        limit = min(opt.timeout + 2, left)
        # Reserve a little time for the engine to report its own failure.
        millis = min(opt.timeout * 1000, int(left * 1000) - 250)
        if millis < 100:
            raise Problem("batch_timeout")
        args = [*common, "--timeout", f"{millis}ms", "--mode", mode]
        if mode == "js":
            args.append("--no-redirect")
        try:
            return invoke(binary, [*args, "--", url], limit)
        except Problem as exc:
            if str(exc) == "runner_timeout" and (left <= opt.timeout + 2 or remaining() <= 0):
                raise Problem("batch_timeout") from None
            raise

    page = request("static")
    missing = (page.get("error") in {"expect", "empty"} or
               (page.get("error") == "extract" and page.get("detail") == "selector did not match"))
    if (opt.js_if_missing and missing and 200 <= page.get("status", 0) < 300
            and "captcha_widget_present" not in page.get("warnings", [])
            and type(page.get("redirects")) is int and page["redirects"] == 0
            and page.get("final_url") == url):
        first = page
        page = request("js")
        page["retried"] = True
        for k in ("requests", "proxied_requests", "bytes", "wall_ms"):
            page[k] = page.get(k, 0) + first.get(k, 0)
        page["worker_peak_kib"] = max(first.get("worker_peak_kib", 0), page.get("worker_peak_kib", 0))
    return page


def compact(page, opt):
    keep = ("ok", "mode", "error", "status", "requests", "proxied_requests",
            "bytes", "scripts", "warnings", "worker_peak_kib", "retried", "redirects")
    row = {k: page[k] for k in keep if k in page}
    row["url"] = source(page["url"])
    if page.get("final_url"):
        row["final_url"] = source(page["final_url"])
    if not row["ok"]:
        detail = page.get("detail", "")
        if detail in DETAILS:
            row["detail"] = DETAILS[detail]
        elif detail.startswith("unsupported content type: "):
            row["detail"] = "unsupported_content_type"
        return row
    full = page.get("text", "")
    text = full.strip()
    if not text:
        row.update(ok=False, error="empty")
        return row
    row["title"] = page.get("title", "")[:200]
    row["text"] = text[:opt.chars]
    row["truncated"] = len(text) > opt.chars or "text_truncated" in page.get("warnings", [])
    if opt.expect and opt.expect not in row["text"]:
        # YiAn checks the entire extracted body. Preserve preview and raw offsets.
        offset = full.find(opt.expect)
        if offset < 0:
            raise Problem("cli_output")
        context = max(0, MAX_EXCERPT - len(opt.expect)) // 2
        start = max(0, min(offset - context, len(full) - MAX_EXCERPT))
        row["match_offset"] = offset
        row["match_excerpt"] = full[start:start + MAX_EXCERPT]
        if len(opt.expect) > MAX_EXCERPT:
            row["match_truncated"] = True
    if opt.links:
        links = []
        for link in page.get("links", []):
            try:
                href, _ = normalize(link["url"])
            except Problem:
                continue
            if len(href) > 512:
                continue
            links.append({"url": source(href), "text": link.get("text", "")[:100]})
            if len(links) == 8:
                break
        row["links"] = links
    return row


def parse_input(opt):
    if opt.batch:
        if opt.urls:
            raise Problem("choose_batch_or_urls")
        lines = sys.stdin.buffer.read((MAX_URL + 2) * MAX_PAGES + 1)
        if len(lines) > (MAX_URL + 2) * MAX_PAGES:
            raise Problem("batch_too_large")
        opt.urls = [line for s in lines.decode("utf-8").split("\n") if (line := s.strip(" \t\r"))]
    if not 1 <= len(opt.urls) <= MAX_PAGES:
        raise Problem("expected_1_to_20_urls")
    if opt.js_if_missing and (not opt.expect or not opt.expect.strip() or len(opt.urls) != 1):
        raise Problem("js_requires_one_url_and_expect")
    if not 1 <= opt.timeout <= 30 or not 1 <= opt.chars <= 32000:
        raise Problem("invalid_budget")
    if len(opt.select.encode()) > 512 or len(opt.expect.encode()) > 1024:
        raise Problem("option_too_long")
    if any(x and not x.strip() for x in (opt.select, opt.expect)):
        raise Problem("empty_option")
    return [normalize(raw) for raw in opt.urls]


def run(opt):
    policy = os.getenv("YIAN_REQUIRE_PROXY", "")
    if policy not in ("", "0", "1"):
        raise Problem("proxy_config")
    opt.require_proxy = opt.require_proxy or policy == "1"
    if opt.doctor:
        if opt.urls or opt.batch or opt.js_if_missing:
            raise Problem("doctor_takes_no_urls")
        binary = locate()
        args = ["--profile", opt.profile, "--config"]
        if opt.require_proxy:
            args.append("--require-proxy")
        info = invoke(binary, args, 4)
        emit({"ok": True, "version": VERSION, "sha256_verified": True,
              "profile": info["profile"], "proxy": info["proxy"], "network_tested": False})
        return 0
    items = parse_input(opt)
    binary = locate()
    blocked = {}
    stop_all = None
    failed = False
    deadline = time.monotonic() + 90
    for index, (url, host) in enumerate(items, 1):
        reason = stop_all or blocked.get(host)
        if time.monotonic() >= deadline:
            reason = "batch_timeout"
        if reason:
            row = dict(failure("skipped", url), reason=reason)
        else:
            try:
                page = read_page(binary, opt, url, lambda: deadline - time.monotonic())
                row = compact(page, opt)
                err = row.get("error")
                if err in PROXY_STOP:
                    stop_all = err
                if err in STOP or row.get("status") in (401, 403, 429):
                    blocked[host] = err or "access_denied"
                    if page.get("final_url"):
                        try:
                            blocked[normalize(page["final_url"])[1]] = blocked[host]
                        except Problem:
                            stop_all = blocked[host]
            except Problem as exc:
                code = str(exc)
                if code != "runner_timeout":
                    stop_all = code
                row = failure(code, url)
        failed |= not row["ok"]
        output({"index": index, **row}, opt.format)
    return int(failed)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        emit(failure("usage"))
        self.exit(2)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--doctor", action="store_true", help="verify the pinned executable without a network request")
    parser.add_argument("--batch", action="store_true", help="read up to 20 URLs from stdin")
    parser.add_argument("--profile", choices=["muse", "gemini", "dot"], default="muse")
    parser.add_argument("--select", default="", metavar="CSS")
    parser.add_argument("--expect", default="", metavar="TEXT")
    parser.add_argument("--js-if-missing", action="store_true", help="allow one JS retry on a trusted URL only")
    parser.add_argument("--require-proxy", action="store_true", default=muse_adapter())
    parser.add_argument("--links", action="store_true")
    parser.add_argument("--format", choices=["jsonl", "md", "text"], default="jsonl")
    parser.add_argument("--chars", type=int, default=3000)
    parser.add_argument("--timeout", type=int, default=12, metavar="SECONDS")
    parser.add_argument("urls", nargs="*")
    try:
        return run(parser.parse_args())
    except Problem as exc:
        emit(failure(str(exc)))
    except (OSError, UnicodeError):
        emit(failure("input_or_filesystem"))
    return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
