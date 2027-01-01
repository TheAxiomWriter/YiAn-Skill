#!/usr/bin/env python3
"""Read explicit public URLs through YiAn. No installation, login or shell evaluation."""
import argparse
from contextlib import contextmanager
import errno
import hashlib
import ipaddress
import json
import os
import re
import select
import signal
import stat
import subprocess
import sys
import time
from urllib.parse import quote, urlsplit, urlunsplit

VERSION = "0.2.2-rc.2"
SKILL_VERSION = "0.1.3-rc.2"
DIGEST = "ba7475010d7bb2bda0a1cc5334c3c6fd0a6db6698966343f31b304fbf86a6932"
LEGACY_DIGEST = "d75a766e3e601079f9107c6809a2bca34999e9bb8879835a17bd5862624eaff2"
MAX_PAGES = 20
MAX_URL = 8192
MAX_EXCERPT = 256
# Only a digest verified by locate() can select a paired protocol.
CAPABILITIES = {
    "ba7475010d7bb2bda0a1cc5334c3c6fd0a6db6698966343f31b304fbf86a6932": frozenset(("permit-v1", "document-v1", "coverage-v1")),
    "553496a3434115a2c8765cc8a7e9762add69821065e23013b20a9c86c4933ebd": frozenset(("permit-v1", "document-v1")),
}
OUTPUT_SECONDS = 12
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


class Cancelled(Exception):
    def __init__(self, signum=None):
        self.status = 124 if signum is None else 128 + signum


def private_pipe(flags=0):
    ends = list(os.pipe2(os.O_CLOEXEC | flags))
    try:
        for i, fd in enumerate(ends):
            if fd < 3:
                import fcntl
                ends[i] = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 3)
                os.close(fd)
        return ends
    except OSError:
        for fd in ends:
            os.close(fd)
        raise


class Owner:
    """Wake promptly on cancellation, including while a pipe is full."""

    def __init__(self):
        self.signum = None
        self.wake = None
        self.stdout = None
        self.cli_lifetime = None
        if sys.platform == "linux" and sys.stdout is not None:
            try:
                self.stdout = sys.stdout.fileno()
            except (AttributeError, OSError, ValueError):
                pass

    def stop(self, signum, _frame):
        # Raising here could interrupt Popen before the caller owns the child.
        if self.signum is None:
            self.signum = signum
            self.close_cli_lifetime()

    def close_cli_lifetime(self):
        writer = self.cli_lifetime
        self.cli_lifetime = None
        if writer is not None:
            # FileIO.close is idempotent if a signal arrives during cleanup.
            writer.close()

    @contextmanager
    def watch_signals(self):
        if sys.platform != "linux":
            yield
            return
        self.wake, writer = private_pipe(os.O_NONBLOCK)
        previous = {}
        try:
            old_wakeup = signal.set_wakeup_fd(writer, warn_on_full_buffer=False)
            try:
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                    previous[sig] = signal.signal(sig, self.stop)
                yield
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
                signal.set_wakeup_fd(old_wakeup)
        finally:
            os.close(self.wake)
            os.close(writer)
            self.wake = None

    def poller(self):
        poller = select.poll()
        if self.wake is not None:
            poller.register(self.wake, select.POLLIN)
        if self.stdout is not None:
            poller.register(self.stdout, 0)
        return poller

    def poll(self, poller, milliseconds):
        if self.signum is not None:
            raise Cancelled(self.signum)
        events = dict(poller.poll(milliseconds))
        if self.signum is not None:
            raise Cancelled(self.signum)
        if events.get(self.stdout, 0) & (select.POLLERR | select.POLLHUP | select.POLLNVAL):
            raise Cancelled(signal.SIGPIPE)
        return events

    def check(self):
        if sys.stdout is None:
            raise Cancelled(signal.SIGPIPE)
        if sys.platform == "linux":
            self.poll(self.poller(), 0)

    def write(self, message):
        self.check()
        try:
            if self.stdout is not None:
                mode = os.fstat(self.stdout).st_mode
                if stat.S_ISFIFO(mode) or os.isatty(self.stdout):
                    # Reopen our pipe or terminal so nonblocking mode applies
                    # only to our writer, even when the caller shares stdout.
                    try:
                        out = os.open(f"/proc/self/fd/{self.stdout}",
                                      os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOCTTY)
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EPERM, errno.ENOENT):
                            raise
                        # The launcher may own the pipe (e.g. WSL). Keep the
                        # inherited flags. Bound each blocking write even if
                        # another writer takes the space after POLLOUT.
                        self.write_ready(self.stdout, message, self.inherited_write)
                        return
                    try:
                        self.write_ready(out, message, lambda data: os.write(out, data))
                    finally:
                        os.close(out)
                    return
                if stat.S_ISSOCK(mode):
                    import socket
                    with socket.socket(fileno=os.dup(self.stdout)) as out:
                        self.write_ready(out.fileno(), message,
                                         lambda data: out.send(data, socket.MSG_DONTWAIT))
                    return
            sys.stdout.write(message)
            sys.stdout.flush()
        except BrokenPipeError:
            raise Cancelled(signal.SIGPIPE) from None
        except OSError as exc:
            if exc.errno == errno.ENXIO:
                raise Cancelled(signal.SIGPIPE) from None
            raise

    def inherited_write(self, data):
        def interrupt(_sig, _frame):
            raise Cancelled(self.signum)

        previous = signal.signal(signal.SIGALRM, interrupt)
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.1)
            return os.write(self.stdout, data[:select.PIPE_BUF])
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def write_ready(self, fd, message, send):
        poller = self.poller()
        poller.register(fd, select.POLLOUT)
        data = memoryview(message.encode("utf-8"))
        deadline = time.monotonic() + OUTPUT_SECONDS
        while data:
            left = deadline - time.monotonic()
            if left <= 0:
                raise Cancelled()
            events = self.poll(poller, int(left * 1000) + 1)
            if events.get(fd, 0) & (select.POLLHUP | select.POLLERR | select.POLLNVAL):
                raise Cancelled(signal.SIGPIPE)
            if not events.get(fd, 0) & select.POLLOUT:
                continue
            try:
                written = send(data)
            except BlockingIOError:
                continue
            if not written:
                raise Cancelled(signal.SIGPIPE)
            data = data[written:]


def emit(obj, owner):
    owner.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")


def output(row, fmt, owner):
    if fmt == "jsonl":
        emit(row, owner)
        return
    # Human-readable exports are derived from this same checked read.
    # Indent untrusted text so it stays literal in rendered Markdown.
    index = row["index"]
    prefix = "## " if fmt == "md" else ""
    lines = [f"{prefix}Page {index}", ""]
    indent = "    " if fmt == "md" else ""
    def literal(value):
        for line in value.splitlines():
            lines.append(indent + re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", line))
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
    owner.write("\n".join(lines) + "\n\n")


def digest(path):
    # Reuse a bounded buffer. Every invocation still hashes the entire file.
    h = hashlib.sha256()
    buf = memoryview(bytearray(131072))
    with open(path, "rb", buffering=0) as stream:
        while size := stream.readinto(buf):
            h.update(buf[:size])
    return h.hexdigest()


def muse_adapter():
    root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    return (os.path.basename(root) == "yian_browser"
            and os.path.isfile(os.path.join(root, "skill.yaml")))


def home_bin_path(muse=None):
    if muse is None:
        muse = muse_adapter()
    home = os.path.expanduser("~")
    if not os.path.isabs(home):
        raise Problem("input_or_filesystem")
    prefix = ("workspace", "tools") if muse else (".local", "share")
    return os.path.join(home, *prefix, "yian-skill", VERSION, "yian")


def home_bin(muse=None):
    # install.py consumes a Path. Keep pathlib off the page-reading path.
    from pathlib import Path
    return Path(home_bin_path(muse))


def locate():
    if sys.platform != "linux" or os.uname().machine not in {"amd64", "x86_64"}:
        raise Problem("linux_amd64_required")
    override = os.getenv("YIAN_BIN")
    if override:
        if not os.path.isabs(override):
            raise Problem("absolute_binary_path_required")
        options = [override]
    else:
        options = [home_bin_path()]
        options.extend(os.path.join(d, "yian") for d in os.get_exec_path() if os.path.isabs(d))
    for path in options:
        try:
            info = os.stat(path)
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                continue
            raise
        if not stat.S_ISREG(info.st_mode):
            continue
        if not os.access(path, os.X_OK):
            raise Problem("binary_not_executable")
        if info.st_size != 17178748 or digest(path) != DIGEST:
            raise Problem("binary_mismatch")
        return os.path.realpath(path, strict=True)
    raise Problem("binary_missing")


def read_fd(fd, owner, *, limit=None, deadline=None, permits=None):
    poller = owner.poller()
    poller.register(fd, select.POLLIN)
    if permits is not None:
        poller.register(permits, select.POLLIN)
    sequence = 1
    data = bytearray()
    while limit is None or len(data) <= limit:
        milliseconds = None
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise Problem("runner_timeout")
            milliseconds = int(left * 1000) + 1
        events = owner.poll(poller, milliseconds)
        if permits is not None and permits.fileno() in events:
            # One local packet per logical request. Never pre-authorize the
            # next hop. No URL, response body or proxy data on this channel.
            try:
                token = permits.recv(2)
                if not token:
                    poller.unregister(permits)
                    permits = None
                else:
                    if sequence > 255 or token != bytes([sequence]):
                        raise Problem("cli_protocol")
                    owner.check()
                    if deadline is not None and time.monotonic() >= deadline:
                        raise Problem("runner_timeout")
                    if permits.send(token) != 1:
                        raise Problem("cli_protocol")
                    sequence += 1
            except (BrokenPipeError, ConnectionResetError):
                poller.unregister(permits)
                permits = None
            except BlockingIOError:
                raise Problem("cli_protocol") from None
        if fd not in events:
            continue
        length = 65536 if limit is None else min(65536, limit + 1 - len(data))
        chunk = os.read(fd, length)
        if not chunk:
            break
        data.extend(chunk)
    return data


def wait_cli(proc, owner, deadline):
    # On Linux, poll exit alongside the owner's wake fd. Popen.wait(timeout)
    # uses backoff on older Python versions, even on a very short-lived CLI.
    if hasattr(os, "pidfd_open") and proc.poll() is None:
        try:
            pidfd = os.pidfd_open(proc.pid)
        except OSError:
            pass  # Older kernel or restricted host. Keep the bounded fallback.
        else:
            try:
                poller = owner.poller()
                poller.register(pidfd, select.POLLIN)
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Problem("runner_timeout")
                owner.poll(poller, int(left * 1000) + 1)
            finally:
                os.close(pidfd)
    while True:
        owner.check()
        left = deadline - time.monotonic()
        if left <= 0:
            raise Problem("runner_timeout")
        try:
            return proc.wait(timeout=min(0.02, left))
        except subprocess.TimeoutExpired:
            pass


def invoke(binary, args, seconds, owner, *, config=False, usage=None):
    # locate() verifies this exact digest and size before any invocation.
    linked = not config and DIGEST != LEGACY_DIGEST
    if linked and "permit-v1" not in CAPABILITIES.get(DIGEST, ()):
        raise Problem("unsupported_capability")
    reader = writer_fd = None
    permits = peer = None
    proc = None
    deadline = time.monotonic() + seconds
    try:
        try:
            pass_fds = ()
            if linked:
                reader, writer_fd = private_pipe()
                owner.cli_lifetime = os.fdopen(writer_fd, "wb", buffering=0)
                writer_fd = None
                import socket
                permits, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                permits.setblocking(False)
                args = [f"--cancel-fd={reader}", f"--permit-fd={peer.fileno()}", *args]
                pass_fds = (reader, peer.fileno())
            owner.check()
            proc = subprocess.Popen(
                [binary, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, pass_fds=pass_fds,
            )
        except OSError:
            raise Problem("binary_start") from None
        if reader is not None:
            os.close(reader)
            reader = None
        if peer is not None:
            peer.close()
            peer = None
        raw = read_fd(proc.stdout.fileno(), owner, deadline=deadline, permits=permits)
        code = wait_cli(proc, owner, deadline)
    finally:
        # Closing the sole writer notifies the CLI even when its stdout is
        # blocked. SIGKILL of this process closes the writer in the kernel.
        owner.close_cli_lifetime()
        if permits is not None:
            permits.close()
        if peer is not None:
            peer.close()
        if writer_fd is not None:
            os.close(writer_fd)
        if reader is not None:
            os.close(reader)
        if proc is not None:
            proc.stdout.close()
            if proc.poll() is None:
                if linked:
                    try:
                        proc.wait(timeout=0.15)
                    except subprocess.TimeoutExpired:
                        pass
                if proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        raise Problem("cli_unreaped") from None
    owner.check()
    if usage is not None:
        usage.update(cli_bytes=len(raw), cli_codepoints=len(raw.decode("utf-8")))
    return decode_frame(raw, code, config)


def decode_frame(raw, code, config=False):
    if code not in (0, 1):
        raise Problem("cli_usage" if code == 2 else "cli_crash")
    if not raw.endswith(b"\n") or raw.count(b"\n") != 1:
        raise Problem("cli_output")
    try:
        obj = json.loads(raw)
    except (ValueError, UnicodeError):
        raise Problem("cli_output") from None
    if not isinstance(obj, dict):
        raise Problem("cli_output")
    if config:
        if code or not isinstance(obj.get("profile"), str) or not isinstance(obj.get("proxy"), dict):
            raise Problem("cli_output")
    elif (obj.get("ok") is not (code == 0) or not isinstance(obj.get("url"), str)
          or obj.get("kind", "page") not in ("page", "section", "outline")):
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


def read_page(binary, opt, url, remaining, owner):
    common = ["--format", "json", "--profile", opt.profile, "-j", "1"]
    if getattr(opt, "records", False) and "coverage-v1" in CAPABILITIES.get(DIGEST, ()):
        common.append("--report-coverage")
    if getattr(opt, "outline", False):
        common.append("--outline")
    if getattr(opt, "section", None) is not None:
        common.extend(["--section", str(opt.section), "--if-content-sha256", opt.if_content_sha256])
    if opt.require_proxy:
        common.append("--require-proxy")
    if opt.links:
        common.append("--links")
    if getattr(opt, "image_index", False):
        common.append("--image-index")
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
            if getattr(opt, "reduced_motion", False):
                args.append("--experiment-reduced-motion")
        try:
            if not getattr(opt, "records", False):
                return invoke(binary, [*args, "--", url], limit, owner)
            attempt = {"mode": mode, "ok": False, "requests": "unknown", "proxied_requests": "unknown",
                       "reported_bytes": "unknown", "cli_bytes": "unknown", "cli_codepoints": "unknown"}
            opt.attempts.append(attempt)
            result = invoke(binary, [*args, "--", url], limit, owner, usage=attempt)
            attempt["ok"] = result["ok"]
            for name in ("requests", "proxied_requests", "bytes"):
                value = result.get(name)
                if name == "proxied_requests" and value is None and result.get("requests", 0) > 0:
                    value = 0  # Engine omits this counter only when zero.
                if type(value) is int and value >= 0:
                    attempt["reported_bytes" if name == "bytes" else name] = value
            if not result["ok"]:
                attempt["error"] = result.get("error", "unknown")
            return result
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
        if detail == "content changed; request a fresh outline":
            row["error"] = "content_changed"
        elif detail in DETAILS:
            row["detail"] = DETAILS[detail]
        elif detail in ("https_downgrade", "cross_origin_redirect", "redirect_limit", "redirect_refused"):
            row["detail"] = detail
        elif detail.startswith("unsupported content type: "):
            row["detail"] = "unsupported_content_type"
        return row
    directory = getattr(opt, "outline", False)
    section = getattr(opt, "section", None)
    kind = "outline" if directory else "section" if section is not None else "page"
    if page.get("kind", kind) != kind or ("outline" in page) != directory:
        raise Problem("cli_output")
    if kind != "page":
        digest_value = page.get("content_sha256")
        if not isinstance(digest_value, str) or not re.fullmatch("[a-f0-9]{64}", digest_value):
            raise Problem("cli_output")
        row.update(kind=kind, content_sha256=digest_value)
        if directory:
            headings = page["outline"]
            if ("text" in page or not isinstance(headings, list) or not 1 <= len(headings) <= 100
                    or type(page.get("outline_truncated", False)) is not bool):
                raise Problem("cli_output")
            row["outline"] = []
            for i, h in enumerate(headings, 1):
                if (not isinstance(h, dict) or type(h.get("index")) is not int or h["index"] != i
                        or type(h.get("level")) is not int or h["level"] not in (1, 2, 3)
                        or not isinstance(h.get("title"), str) or not h["title"].strip()
                        or len(h["title"].encode()) > 240):
                    raise Problem("cli_output")
                row["outline"].append({k: h[k] for k in ("index", "level", "title")})
            row["outline_truncated"] = page.get("outline_truncated", False)
            return row
        if digest_value != opt.if_content_sha256:
            raise Problem("content_changed")
        row["section"] = section
    elif "content_sha256" in page:
        raise Problem("cli_output")
    full = page.get("text", "")
    if not isinstance(full, str):
        raise Problem("cli_output")
    records = getattr(opt, "records", False)
    text = full if records else full.strip()
    if not text.strip():
        row.update(ok=False, error="empty")
        return row
    row["title"] = page.get("title", "")[:200]
    row["text"] = text[:opt.chars]
    row["truncated"] = len(text) > opt.chars or "text_truncated" in page.get("warnings", [])
    if records and "coverage-v1" in CAPABILITIES.get(DIGEST, ()):
        if page.get("coverage") not in (None, "unknown", "incomplete", "complete"):
            raise Problem("cli_output")
        row["coverage"] = page.get("coverage") or "unknown"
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
    if getattr(opt, "image_index", False):
        images = page.get("images", [])
        omitted = page.get("images_omitted", 0)
        if not isinstance(images, list) or len(images) > 20 or type(omitted) is not int or omitted < 0:
            raise Problem("cli_output")
        row.update(images=[], images_omitted=omitted)
        for i, image in enumerate(images, 1):
            if (not isinstance(image, dict) or type(image.get("id")) is not int or image["id"] != i
                    or not all(isinstance(image.get(k), str) for k in ("display_url", "alt", "context"))
                    or type(image.get("redacted")) is not bool):
                raise Problem("cli_output")
            row["images"].append(dict(id=i, display_url=source(image["display_url"]),
                                      alt=image["alt"][:320], context=image["context"][:256],
                                      redacted=image["redacted"]))
    return row


def manual_url(value):
    """The caller attests to a user-typed value, never browser-discovered input."""
    if re.match(r"(?i)^https?://", value):
        return value
    host = value.split("/", 1)[0]
    if (not value.isascii() or any(c.isspace() for c in value) or "?" in value or "#" in value
            or "\\" in value or not re.fullmatch(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", host)
            or host.lower().endswith((".invalid", ".test", ".example", ".onion", ".arpa", ".lan", ".home"))
            or any(s.startswith("xn--") for s in host.lower().split("."))):
        raise Problem("invalid_url")
    return "https://" + value


def parse_input(opt, owner):
    if opt.user_url:
        if opt.batch or len(opt.urls) != 1:
            raise Problem("incompatible_options")
        opt.urls = [manual_url(opt.urls[0])]
    if opt.batch:
        if opt.urls:
            raise Problem("choose_batch_or_urls")
        if sys.stdin is None:
            raise Problem("input_or_filesystem")
        limit = (MAX_URL + 2) * MAX_PAGES
        lines = (read_fd(sys.stdin.fileno(), owner, limit=limit) if sys.platform == "linux"
                 else sys.stdin.buffer.read(limit + 1))
        if len(lines) > limit:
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


def route_facts(row):
    reason = row.get("detail")
    if reason not in ("redirect_limit", "redirect_refused", "https_downgrade", "cross_origin_redirect"):
        reason = row.get("error")
        if reason not in STOP | PROXY_STOP | {"url", "blocked", "skipped"}:
            reason = None if row.get("ok") else "unknown"
    return {"followed_redirects": row.get("redirects", "unknown"),
            "refusal": reason, "reputation": "not_checked"}


def mark_record(index, row, opt):
    # Trust and control fields come from the reader, never from the document.
    scope = row.get("kind") or ("selection" if opt.select else "article")
    coverage = "unknown"
    if not row["ok"] or row.get("truncated") or row.get("coverage") == "incomplete":
        coverage = "incomplete"
    elif (row.get("coverage") == "complete" and scope == "article" and row.get("mode") == "static"
          and row.get("text") and "coverage-v1" in CAPABILITIES.get(DIGEST, ())
          and all(w in ("table_structure_incomplete", "image_limit", "image_refs_omitted")
                  for w in row.get("warnings", []))):
        coverage = "complete"
    return {
        **row, "index": index, "id": f"p{index}", "trust": "untrusted",
        "untrusted_fields": [k for k in ("url", "final_url", "title", "text", "links",
                                        "outline", "match_excerpt", "images", "plugin_text") if k in row],
        "observed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "route": route_facts(row),
        "author": None, "date": None, "scope": scope, "rule": "yian-text-v1",
        "coverage": coverage,
        "warnings": row.get("warnings", []),
    }


class Usage:
    """Known counts only. A failed engine may have consumed unobservable bytes."""
    def __init__(self, inputs):
        self.counts = dict(inputs=inputs, attempts=0, succeeded=0, failed=0, skipped=0,
                           known_requests=0, unknown_attempts=0, skill_bytes=0, skill_codepoints=0)

    def line(self, row, attempts, last, *, brief=False):
        totals = self.counts
        counts = [a["requests"] for a in attempts if type(a["requests"]) is int]
        totals["attempts"] += len(attempts)
        totals["known_requests"] += sum(counts)
        totals["unknown_attempts"] += len(attempts) - len(counts)
        totals["skipped" if row.get("error") == "skipped" else "succeeded" if row["ok"] else "failed"] += 1
        entry = dict(attempts=attempts, known_requests=sum(counts), usage_partial=True,
                     application_bytes="unknown", decoded_bytes="unknown", host_message_bytes="unknown",
                     host_message_codepoints="unknown", model_tokens="unknown", cache_tokens="unknown",
                     searches="unknown", skill_bytes=0, skill_codepoints=0)
        if brief:
            entry = dict(attempt_count=len(attempts), known_requests=sum(counts),
                         usage_partial=True, model_tokens="unknown", skill_bytes=0, skill_codepoints=0)
        record = dict(row, usage=entry)
        if last:
            record["task_usage"] = dict(totals)
        # Include the actual UTF-8 line, including these counters and the final LF.
        for _ in range(12):
            raw = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            sizes = dict(skill_bytes=len(raw.encode()), skill_codepoints=len(raw))
            if all(entry[k] == v for k, v in sizes.items()):
                for k, v in sizes.items():
                    totals[k] += v
                return raw
            entry.update(sizes)
            if last:
                record["task_usage"].update({k: totals[k] + v for k, v in sizes.items()})
        raise Problem("usage_unavailable")


def run(opt, owner):
    policy = os.getenv("YIAN_REQUIRE_PROXY", "")
    if policy not in ("", "0", "1"):
        raise Problem("proxy_config")
    opt.require_proxy = opt.require_proxy or policy == "1"
    if opt.records and (opt.doctor or opt.format != "jsonl"):
        raise Problem("incompatible_options")
    document = opt.outline or opt.section is not None
    if (opt.brief and not opt.records
            or opt.reduced_motion and not opt.js_if_missing
            or opt.image_index and (document or opt.select or opt.js_if_missing or opt.format != "jsonl")
            or opt.doctor and (opt.image_index or opt.reduced_motion)):
        raise Problem("incompatible_options")
    if document or opt.if_content_sha256 is not None:
        if (not document or opt.batch or len(opt.urls) != 1 or opt.js_if_missing or opt.doctor
                or opt.format != "jsonl" or opt.outline and (opt.section is not None or opt.expect or opt.links)
                or opt.outline and opt.if_content_sha256 is not None
                or opt.section is not None and (not 1 <= opt.section <= 100 or not
                    re.fullmatch("[0-9a-f]{64}", opt.if_content_sha256 or ""))):
            raise Problem("incompatible_options")
    if opt.doctor:
        if opt.urls or opt.batch or opt.js_if_missing or opt.user_url:
            raise Problem("doctor_takes_no_urls")
        binary = locate()
        args = ["--profile", opt.profile, "--config"]
        if opt.require_proxy:
            args.append("--require-proxy")
        info = invoke(binary, args, 4, owner, config=True)
        # The filesystem layout and the engine's memory profile are independent.
        from pathlib import Path
        parents = Path(__file__).resolve().parents
        layout = parents[3].name if len(parents) >= 4 else ""
        emit({"ok": True, "version": VERSION, "skill_version": SKILL_VERSION, "sha256_verified": True,
              "engine_sha256": DIGEST, "layout": "muse" if muse_adapter() else
              {".agents": "agents", ".claude": "claude"}.get(layout, "standalone"),
              "profile": info["profile"], "proxy": info["proxy"], "network_tested": False}, owner)
        return 0
    items = parse_input(opt, owner)
    binary = locate()
    if document and "document-v1" not in CAPABILITIES.get(DIGEST, ()):
        raise Problem("unsupported_capability")
    blocked = {}
    stop_all = None
    failed = False
    deadline = time.monotonic() + 90
    usage = Usage(len(items)) if opt.records else None
    for index, (url, host) in enumerate(items, 1):
        owner.check()
        if usage:
            opt.attempts = []
        reason = stop_all or blocked.get(host)
        if time.monotonic() >= deadline:
            reason = "batch_timeout"
        if reason:
            row = dict(failure("skipped", url), reason=reason)
        else:
            try:
                page = read_page(binary, opt, url, lambda: deadline - time.monotonic(), owner)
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
        if usage:
            owner.write(usage.line(mark_record(index, row, opt), opt.attempts, index == len(items),
                                   brief=opt.brief))
        else:
            output({"index": index, **row}, opt.format, owner)
    return int(failed)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        emit(failure("usage"), self.owner)
        self.exit(2)


def main():
    owner = Owner()
    # Fixed width avoids importing terminal sizing and compression libraries
    # for every noninteractive page on Python 3.10–3.12.
    parser = Parser(description=__doc__, allow_abbrev=False,
                    formatter_class=lambda prog: argparse.HelpFormatter(prog, width=80))
    parser.owner = owner
    parser.add_argument("--doctor", action="store_true", help="verify the pinned executable without a network request")
    parser.add_argument("--batch", action="store_true", help="read up to 20 URLs from stdin")
    parser.add_argument("--records", action="store_true", help="emit typed JSONL with untrusted page data")
    parser.add_argument("--brief", action="store_true", help="summarize attempt usage in --records")
    parser.add_argument("--image-index", action="store_true", help="static article JSONL display references only")
    parser.add_argument("--experiment-reduced-motion", dest="reduced_motion", action="store_true",
                        help="use reduced motion only on an authorized --js-if-missing retry")
    parser.add_argument("--user-url", action="store_true", help="one directly typed ASCII domain/path may omit https://")
    parser.add_argument("--profile", choices=["muse", "gemini", "dot"], default="muse")
    parser.add_argument("--select", default="", metavar="CSS")
    parser.add_argument("--outline", action="store_true", help="one static document outline, paired engine only")
    parser.add_argument("--section", type=int, help="one static section with --if-content-sha256")
    parser.add_argument("--if-content-sha256", type=str.lower, metavar="HEX")
    parser.add_argument("--expect", default="", metavar="TEXT")
    parser.add_argument("--js-if-missing", action="store_true", help="allow one JS retry on a trusted URL only")
    parser.add_argument("--require-proxy", action="store_true", default=muse_adapter())
    parser.add_argument("--links", action="store_true")
    parser.add_argument("--format", choices=["jsonl", "md", "text"], default="jsonl")
    parser.add_argument("--chars", type=int, default=3000)
    parser.add_argument("--timeout", type=int, default=12, metavar="SECONDS")
    parser.add_argument("urls", nargs="*")
    try:
        with owner.watch_signals():
            try:
                owner.check()
                return run(parser.parse_args(), owner)
            except Problem as exc:
                emit(failure(str(exc)), owner)
            except (OSError, UnicodeError):
                emit(failure("input_or_filesystem"), owner)
    except Cancelled as exc:
        return exc.status
    return 2


if __name__ == "__main__":
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
