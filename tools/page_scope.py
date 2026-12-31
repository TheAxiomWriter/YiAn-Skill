#!/usr/bin/env python3
"""Probe the current anonymous page lifecycle against a loopback HTTP fixture."""

import argparse
import base64
import ctypes
import hashlib
import http.server
import json
import os
from pathlib import Path
import platform
import re
import secrets
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, urlsplit


HOST = "scope.yian.test"
ORIGIN = f"http://{HOST}"
COOKIE = "page_scope_marker"
SCOPES = ("home", "tmp", "work", "state")
OUTPUT_LIMIT = 64 << 10
SCAN_ENTRY_LIMIT = 256
SCAN_BYTE_LIMIT = 1 << 20
PROCESS_TIMEOUT = 8
SEED_TEXT = "COOKIE_IN_SAME_ORIGIN_REDIRECT"
FRESH_TEXT = "INDEPENDENT_PAGE_HAS_NO_COOKIE"
NAMED_TEXT = "NAMED_LOCAL_SESSION_REUSED_COOKIE"
WRONG_TEXT = "UNEXPECTED_COOKIE_STATE"


class DiagnosticError(Exception):
    """A safe error label for returning results without child output or paths."""


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(131072):
            result.update(chunk)
    return result.hexdigest()


def stage_pair(directory, stage):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise DiagnosticError("invalid_manifest")
    pins = {}
    for key, label in (("binary", "yian"), ("reader", "read.py")):
        pin = manifest.get(key)
        if not isinstance(pin, str) or re.fullmatch(r"[0-9a-fA-F]{64}", pin) is None:
            raise DiagnosticError(f"invalid_{key}_pin")
        source = directory / label
        if not source.is_file() or digest(source) != pin.lower():
            raise DiagnosticError(f"{key}_digest_mismatch")
        staged = stage / label
        shutil.copyfile(source, staged)
        if digest(staged) != pin.lower():
            raise DiagnosticError(f"staged_{key}_digest_mismatch")
        staged.chmod(0o500 if key == "binary" else 0o400)
        pins[key] = pin.lower()
    pins["binary_bytes"] = (stage / "yian").stat().st_size
    declared = manifest.get("size")
    if declared is not None and (type(declared) is not int or declared != pins["binary_bytes"]):
        raise DiagnosticError("binary_size_mismatch")
    return pins


def cookie_state(values, marker):
    if not values:
        return "none"
    if values == [f"{COOKIE}={marker}"]:
        return "marker"
    return "other"


class ScopeProxy(http.server.ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, authorization):
        super().__init__(("127.0.0.1", 0), ScopeHandler)
        self.authorization = authorization
        self.routes = {}
        self.events = {}
        self.unexpected = []
        self.condition = threading.Condition()

    def register(self, key, marker, named=False):
        phases = ("seed", "hop", "reuse" if named else "fresh")
        with self.condition:
            for phase in phases:
                path = f"/{key}/{phase}"
                self.routes[path] = (key, phase, marker)

    def rejected(self, label):
        with self.condition:
            self.unexpected.append({"reason": label, "at_ns": time.monotonic_ns()})

    def handle_error(self, _request, _address):
        self.rejected("proxy_handler_error")

    def trace(self, key, count):
        def complete():
            rows = self.events.get(key, ())
            return len(rows) >= count and all(row["reply_finished_ns"] is not None for row in rows)

        with self.condition:
            self.condition.wait_for(complete, timeout=0.75)
            return [dict(row) for row in self.events.get(key, ())]


class ScopeHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def setup(self):
        self.request.settimeout(2)
        super().setup()

    def parse_request(self):
        valid = super().parse_request()
        if not valid or self.command != "GET":
            self.server.rejected("unexpected_method_or_frame")
            if valid:
                self.send_error(405)
            return False
        return True

    def do_GET(self):
        received = time.monotonic_ns()
        try:
            target = urlsplit(self.path)
        except ValueError:
            self.server.rejected("unrecognized_target")
            self.send_error(400)
            return
        with self.server.condition:
            route = self.server.routes.get(target.path)
        if target.scheme != "http" or target.netloc != HOST or target.query or target.fragment or route is None:
            self.server.rejected("unrecognized_target")
            self.send_error(403)
            return

        key, phase, marker = route
        auth = self.headers.get("Proxy-Authorization") == self.server.authorization
        cookies = cookie_state(self.headers.get_all("Cookie"), marker)
        headers = {}
        if not auth:
            status, text = 407, ""
        elif phase == "seed":
            status, text = 302, ""
            headers["Location"] = f"/{key}/hop"
            headers["Set-Cookie"] = f"{COOKIE}={marker}; Path=/; HttpOnly"
        else:
            status = 200
            expected = {
                "hop": ("marker", SEED_TEXT), "fresh": ("none", FRESH_TEXT), "reuse": ("marker", NAMED_TEXT),
            }
            wanted, text = expected[phase]
            if cookies != wanted:
                text = WRONG_TEXT
        event = {
            "phase": phase, "request_ns": received, "reply_started_ns": time.monotonic_ns(),
            "reply_finished_ns": None, "reply_written": False,
            "authorized": auth, "cookie_state": cookies, "status": status,
            "fixture_set_cookie": "Set-Cookie" in headers,
            "same_origin_redirect": "Location" in headers,
        }
        with self.server.condition:
            self.server.events.setdefault(key, []).append(event)
            self.server.condition.notify_all()
        try:
            body = text.encode("ascii")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except OSError:
            pass
        else:
            with self.server.condition:
                event["reply_written"] = True
        finally:
            with self.server.condition:
                event["reply_finished_ns"] = time.monotonic_ns()
                self.server.condition.notify_all()


def make_scope(path):
    path.mkdir(mode=0o700)
    roots = {}
    for label in SCOPES:
        root = path / label
        root.mkdir(mode=0o700)
        roots[label] = root
    return roots


def scan_root(root, needles, credentials=()):
    """Post-run snapshot. Bounded regular file reads and no symlink traversal."""
    stats = {
        "entries": 0, "marker_hits": 0, "marker_file_hits": 0,
        "credential_hits": 0, "special_entries": 0, "bytes_read": 0, "complete": True,
    }
    try:
        if root.is_symlink() or not root.is_dir():
            stats["complete"] = False
            return stats
        pending = [root]
        while pending:
            with os.scandir(pending.pop()) as items:
                for item in items:
                    stats["entries"] += 1
                    if stats["entries"] > SCAN_ENTRY_LIMIT:
                        stats["complete"] = False
                        return stats
                    name = os.fsencode(item.name)
                    hit = any(needle in name for needle in needles)
                    credential = any(needle in name for needle in credentials)
                    if item.is_dir(follow_symlinks=False):
                        pending.append(item.path)
                    elif item.is_file(follow_symlinks=False):
                        left = SCAN_BYTE_LIMIT - stats["bytes_read"]
                        with open(item.path, "rb") as stream:
                            data = stream.read(left + 1)
                        stats["bytes_read"] += min(len(data), left)
                        scanned = data[:left]
                        file_hit = any(needle in scanned for needle in needles)
                        hit = hit or file_hit
                        credential = credential or any(needle in scanned for needle in credentials)
                        stats["marker_file_hits"] += int(file_hit)
                        if len(data) > left:
                            stats["complete"] = False
                    else:
                        stats["special_entries"] += 1
                        stats["complete"] = False
                    stats["marker_hits"] += int(hit)
                    stats["credential_hits"] += int(credential)
                    if not stats["complete"]:
                        return stats
    except OSError:
        stats["complete"] = False
    return stats


def scope_snapshot(roots, needles, credentials=()):
    return {name: scan_root(path, needles, credentials) for name, path in roots.items()}


def empty_snapshot(snapshot):
    return all(item["complete"] and not item["entries"] and not item["marker_hits"] for item in snapshot.values())


def child_environment(stage, roots, endpoint):
    return {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "HOME": str(roots["home"]),
        "TMPDIR": str(roots["tmp"]),
        "TMP": str(roots["tmp"]),
        "TEMP": str(roots["tmp"]),
        "YIAN_STATE_DIR": str(roots["state"]),
        "XDG_STATE_HOME": str(roots["state"]),
        "YIAN_BIN": str(stage / "yian"),
        "YIAN_REQUIRE_PROXY": "1",
        "HTTP_PROXY": endpoint,
        "HTTPS_PROXY": endpoint,
    }


def set_subreaper():
    if sys.platform != "linux":
        raise DiagnosticError("linux_required_for_process_tree_probe")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:
        raise DiagnosticError("child_subreaper_unavailable")


def reap_remaining(adopted):
    # The HTTP fixture has no child processes. Call only after our launcher has
    # been reaped by Popen. Then only adopted descendants can remain.
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return True
        if not pid:
            return False
        adopted.append({"pid": pid, "exit_code": os.waitstatus_to_exitcode(status)})


def cleanup_process(process, adopted):
    if process.poll() is None:
        process.kill()
        process.wait(timeout=2)
    owner = os.getpid()
    path = Path(f"/proc/{owner}/task/{owner}/children")
    end = time.monotonic() + 2
    while time.monotonic() < end:
        if reap_remaining(adopted):
            return
        # Linux lists only our current children here; their PIDs are reserved
        # until reaped. Do not signal any PID obtained from a fixture request.
        for pid in map(int, path.read_text(encoding="ascii").split()):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.005)
    raise DiagnosticError("cleanup_timed_out")


def observe_process(command, env, cwd):
    streams = {"stdout": bytearray(), "stderr": bytearray()}
    row = {
        "started_ns": time.monotonic_ns(), "leader_exit_ns": None, "tree_reaped_ns": None,
        "adopted": [], "errors": [],
    }
    proc = subprocess.Popen(
        command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, close_fds=True, start_new_session=True,
    )
    row["launcher_pid"] = proc.pid
    end = time.monotonic() + PROCESS_TIMEOUT
    try:
        with selectors.DefaultSelector() as poller:
            for name in streams:
                pipe = getattr(proc, name)
                os.set_blocking(pipe.fileno(), False)
                poller.register(pipe, selectors.EVENT_READ, name)
            while time.monotonic() < end:
                if proc.poll() is not None:
                    if row["leader_exit_ns"] is None:
                        row["leader_exit_ns"] = time.monotonic_ns()
                    if reap_remaining(row["adopted"]) and not poller.get_map():
                        row["tree_reaped_ns"] = time.monotonic_ns()
                        break
                for key, _ in poller.select(0.005):
                    try:
                        data = os.read(key.fd, 8192)
                    except BlockingIOError:
                        continue
                    if data:
                        streams[key.data].extend(data)
                    else:
                        poller.unregister(key.fileobj)
                if sum(map(len, streams.values())) > OUTPUT_LIMIT:
                    row["errors"].append("child_output_limit")
                    break
        if row["tree_reaped_ns"] is None and not row["errors"]:
            row["errors"].append("child_or_tree_timeout")
    finally:
        try:
            if row["tree_reaped_ns"] is None:
                cleanup_process(proc, row["adopted"])
                row["forced_cleanup_ns"] = time.monotonic_ns()
        finally:
            proc.stdout.close()
            proc.stderr.close()
    row.update(exit_code=proc.returncode, stdout_bytes=len(streams["stdout"]), stderr_bytes=len(streams["stderr"]))
    if row["adopted"]:
        row["errors"].append("launcher_left_adopted_descendants")
    return row, streams


def apply_result_checks(row, streams, expected_text, expected_count, expected_url, markers):
    if any(marker in stream for marker in markers for stream in streams.values()):
        row["errors"].append("marker_in_child_output")
    try:
        payload = json.loads(streams["stdout"])
    except (UnicodeError, ValueError):
        payload = None
    if (
        row["exit_code"] != 0 or not isinstance(payload, dict) or payload.get("ok") is not True
        or payload.get("status") != 200 or payload.get("mode") != "static"
        or payload.get("text") != expected_text or payload.get("requests") != expected_count
        or payload.get("proxied_requests") != expected_count
        or payload.get("redirects", 0) != expected_count - 1
        or payload.get("final_url") != expected_url
    ):
        row["errors"].append("unexpected_child_result")
    else:
        # Copy expected scalar proof fields only. Do not include raw child output.
        row["verified_result"] = {"requests": expected_count, "proxied_requests": expected_count,
                                  "redirects": expected_count - 1, "status": 200}


def exact_trace(events, expected, process):
    if process["tree_reaped_ns"] is None or len(events) != len(expected):
        return False
    for event, (phase, marker, status) in zip(events, expected):
        when = event.get("request_ns")
        begin, finish = event.get("reply_started_ns"), event.get("reply_finished_ns")
        if (
            when is None or not process["started_ns"] <= when <= process["tree_reaped_ns"]
            or begin is None or finish is None or not when <= begin <= finish
            or event.get("phase") != phase or event.get("cookie_state") != marker
            or event.get("status") != status or event.get("authorized") is not True
            or event.get("reply_written") is not True
            or event.get("fixture_set_cookie") != (status == 302)
            or event.get("same_origin_redirect") != (status == 302)
        ):
            return False
    return all(a["request_ns"] <= b["request_ns"] for a, b in zip(events, events[1:]))


def exercise_pair(server, stage, roots, endpoint, key, sensitivities, named=False):
    cookie = secrets.token_hex(16)
    cookie_markers = (cookie.encode("ascii"),)
    markers = (*cookie_markers, *sensitivities)
    server.register(key, cookie, named)
    env = child_environment(stage, roots, endpoint)
    common = ["--profile", "muse", "--require-proxy"]
    if named:
        command = [
            str(stage / "yian"), *common, "--format", "json", "--timeout", "3s",
            "--mode", "static", "--session", "page-scope-positive",
        ]
    else:
        command = [
            sys.executable, "-I", "-B", str(stage / "read.py"),
            *common, "--format", "jsonl", "--timeout", "3",
        ]
    first, streams = observe_process([*command, "--", f"{ORIGIN}/{key}/seed"], env, roots["work"])
    apply_result_checks(first, streams, SEED_TEXT, 2, f"{ORIGIN}/{key}/hop", markers)
    first["proxy"] = server.trace(key, 2)
    first["scope_snapshot"] = scope_snapshot(roots, cookie_markers, sensitivities)
    first["proxy_verified"] = exact_trace(first["proxy"], (("seed", "none", 302), ("hop", "marker", 200)), first)
    if not first["proxy_verified"]:
        first["errors"].append("seed_or_same_origin_hop_verification_failed")

    phase, text, expected_cookie = ("reuse", NAMED_TEXT, "marker") if named else ("fresh", FRESH_TEXT, "none")
    last, streams = observe_process([*command, "--", f"{ORIGIN}/{key}/{phase}"], env, roots["work"])
    apply_result_checks(last, streams, text, 1, f"{ORIGIN}/{key}/{phase}", markers)
    whole = server.trace(key, 3)
    last["proxy"] = whole[2:]
    last["scope_snapshot"] = scope_snapshot(roots, cookie_markers, sensitivities)
    last["proxy_verified"] = whole[:2] == first["proxy"] and exact_trace(last["proxy"], ((phase, expected_cookie, 200),), last)
    if not last["proxy_verified"]:
        last["errors"].append("independent_request_verification_failed")

    if named:
        for row in (first, last):
            state = row["scope_snapshot"]["state"]
            other_roles_empty = empty_snapshot({k: v for k, v in row["scope_snapshot"].items() if k != "state"})
            if not state["complete"] or not state["marker_file_hits"] or not other_roles_empty:
                row["errors"].append("named_state_positive_control_missing")
            if state["credential_hits"]:
                row["errors"].append("proxy_credential_in_named_state")
    else:
        for row in (first, last):
            if not empty_snapshot(row["scope_snapshot"]):
                row["errors"].append("tracked_anonymous_directory_not_empty_or_unverified")
    for row in (first, last):
        row["ok"] = not row["errors"]
    return {"first": first, "next": last, "ok": first["ok"] and last["ok"]}


REPORT_LIMITS = [
    "This is a fixed local diagnostic of the supplied executable and reader, with no product mode enabled.",
    "Directory snapshots run after process reaping. They do not observe temporary writes later deleted, "
    "open handles during the task, or paths outside the four tracked roots.",
    "Temporary directory variables are supplied to the launcher. The browser controls which environment "
    "variables reach its own workers.",
    "No system filesystem or network sandbox is installed. Host logs, swap, filesystem caches and prior "
    "external requests are outside this diagnostic.",
    "Only a same-origin 302 and a later separate invocation are covered. Failure, cancellation, resource "
    "budgets and cross-origin behavior need separate tests.",
]


def run_suite(pair, rounds, named):
    source = pair.resolve(strict=True)
    if not source.is_dir():
        raise DiagnosticError("expected_qa_directory")
    set_subreaper()
    password = secrets.token_hex(16) + ":#%@"
    user = "page-scope-fixture"
    escaped = quote(password, safe="")
    token = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    sensitivities = tuple(value.encode() for value in (password, escaped, token))
    with tempfile.TemporaryDirectory(prefix="yian-f10-probe-") as directory:
        scratch = Path(directory)
        stage = scratch / "qa"
        stage.mkdir(mode=0o700)
        pins = stage_pair(source, stage)
        with ScopeProxy("Basic " + token) as server:
            endpoint = f"http://{user}:{escaped}@127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            cases = []
            positive = None
            try:
                for number in range(1, rounds + 1):
                    key = f"anon-{number}"
                    roots = make_scope(scratch / key)
                    result = exercise_pair(server, stage, roots, endpoint, key, sensitivities)
                    cases.append(dict(result, round=number))
                if named:
                    roots = make_scope(scratch / "named-positive")
                    positive = exercise_pair(server, stage, roots, endpoint, "named-positive", sensitivities, True)
            finally:
                server.shutdown()
                thread.join(timeout=2)
        # server_close waits for the fixture's request handlers. Catch any
        # late record that was not in the post-process trace for its own pair.
        with server.condition:
            unexpected = list(server.unexpected)
            final_cases = [(f"anon-{case['round']}", case) for case in cases]
            if positive is not None:
                final_cases.append(("named-positive", positive))
            trace_changed = [
                key for key, case in final_cases
                if server.events.get(key, []) != case["first"]["proxy"] + case["next"]["proxy"]
            ]
    removed = not scratch.exists()
    invocations = [item[phase] for item in cases for phase in ("first", "next")]
    all_tree_reaped = sum(item["tree_reaped_ns"] is not None for item in invocations)
    all_dirs_empty = sum(empty_snapshot(item["scope_snapshot"]) for item in invocations)
    status = (
        removed and not unexpected and not trace_changed
        and all(case["ok"] for case in cases) and (positive is None or positive["ok"])
    )
    return {
        "diagnostic": "f10_anonymous_page_scope", "ok": status,
        "python": platform.python_version(), "kernel": platform.release(), "qa": pins,
        "isolated_scope_removed": removed, "unexpected_proxy_events": unexpected,
        "late_or_changed_proxy_traces": trace_changed,
        "summary": {
            "anonymous_rounds": rounds,
            "rounds_passed": sum(case["ok"] for case in cases),
            "cookie_retained_across_same_origin_302": sum(case["first"]["proxy_verified"] for case in cases),
            "next_independent_request_had_no_cookie": sum(case["next"]["proxy_verified"] for case in cases),
            "anonymous_invocations": len(invocations),
            "anonymous_trees_reaped": all_tree_reaped,
            "anonymous_post_run_empty_snapshots": all_dirs_empty,
        },
        "rounds": cases, "named_control": positive,
        "observation_boundary": REPORT_LIMITS,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("qa_directory", type=Path, help="approved directory with yian, read.py and manifest.json")
    parser.add_argument("--runs", type=int, default=10, help="number of anonymous invocation pairs")
    parser.add_argument("--named-control", action="store_true", help="also test a synthetic named engine session in a separate scope")
    opt = parser.parse_args()
    if not 1 <= opt.runs <= 1000:
        parser.error("--runs must be between 1 and 1000")
    try:
        result = run_suite(opt.qa_directory, opt.runs, opt.named_control)
    except DiagnosticError as exc:
        result = {"ok": False, "error": str(exc)}
        code = 2
    except (OSError, ValueError, subprocess.SubprocessError, RuntimeError) as exc:
        result = {"ok": False, "error": "diagnostic_unavailable", "error_type": type(exc).__name__}
        code = 2
    else:
        code = 0 if result["ok"] else 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return code


if __name__ == "__main__":
    sys.exit(main())
