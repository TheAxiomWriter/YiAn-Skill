"""Benchmark the verified Linux reader on synthetic pages behind a loopback Basic proxy."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import runpy
import signal
import statistics
import subprocess
import tempfile
import time

suite = runpy.run_path(str(Path(__file__).with_name("test_skill.py")))
checks = suite["Checks"]
INTERVAL = 0.002
CASES = ("static", "dynamic", "batch20", "timeout", "worker_crash")


def rss(pid):
    pending, seen, total = [pid], set(), 0
    while pending:
        child = pending.pop()
        if child in seen:
            continue
        seen.add(child)
        base = Path("/proc") / str(child)
        try:
            for line in (base / "status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
            for f in (base / "task").glob("*/children"):
                try:
                    pending.extend(int(n) for n in f.read_text().split())
                except OSError:
                    pass
        except OSError:
            pass
    return total, seen


def interrupt_fixture_worker(root, descendants):
    """Only signal the benchmark's verified worker, pinned with pidfd against PID reuse."""
    for pid in descendants - {root}:
        proc = Path("/proc") / str(pid)
        try:
            fd = os.pidfd_open(pid)
        except ProcessLookupError:
            continue
        try:
            if (proc / "cmdline").read_bytes().split(b"\0")[1:] != [b"--internal-page", b""]:
                continue
            if not (proc / "exe").samefile(suite["ENGINE"]) or pid not in rss(root)[1]:
                continue
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            return True
        except FileNotFoundError:
            continue
        finally:
            os.close(fd)
    return False


def measure(env, case, profile, run):
    dynamic = case == "dynamic"
    recovery = case in ("timeout", "worker_crash")
    text = "Dynamic article" if dynamic else "Example article"
    args = ["--profile", profile, "--require-proxy", "--expect", text]
    targets = [suite["A"] + "/ok"] * (20 if case == "batch20" else 1)
    if dynamic:
        args.append("--js-if-missing")
        targets = [suite["A"] + "/dynamic"]
    if recovery:
        args.extend(["--timeout", "1" if case == "timeout" else "4"])
        targets = [suite["A"] + "/hold", suite["B"] + "/ok"]
    cmd = [*suite["PY"], str(suite["READER"]), *args, "--", *targets]
    hits, hold = suite["HITS"], suite["HOLD"]
    hits.clear()
    hold.clear()
    peak, polls, max_gap = 0, 0, 0
    interrupted = False
    with tempfile.TemporaryFile() as output:
        start = last = time.monotonic()
        with subprocess.Popen(cmd, env=env, stdout=output, stderr=subprocess.DEVNULL) as proc:
            try:
                while proc.poll() is None:
                    now = time.monotonic()
                    max_gap = max(max_gap, now - last)
                    last = now
                    total, descendants = rss(proc.pid)
                    polls += 1
                    peak = max(peak, total)
                    if case == "worker_crash" and not interrupted and hits == [("a.test", "/hold")]:
                        interrupted = interrupt_fixture_worker(proc.pid, descendants)
                    if now - start > 100:
                        raise RuntimeError("Benchmark exceeded reader deadline")
                    time.sleep(INTERVAL)
            finally:
                hold.set()
                if proc.poll() is None:
                    proc.kill()
            end = time.monotonic()
        output.seek(0)
        raw = output.read().decode("utf-8")
    rows = [json.loads(line) for line in raw.splitlines()]
    expected_hits = [("a.test", "/dynamic")] * 2 if dynamic else [("a.test", "/ok")] * len(targets)
    if recovery:
        expected_hits = [("a.test", "/hold"), ("b.test", "/ok")]
    if (hits != expected_hits or proc.returncode != int(recovery)
            or [r["index"] for r in rows] != list(range(1, len(targets) + 1))):
        raise RuntimeError(f"{case}: unexpected proxy trace, status or ordering")
    if recovery and (rows[0]["ok"] or rows[0].get("error") != case or interrupted != (case == "worker_crash")):
        raise RuntimeError(f"{case}: failure injection did not reach the intended worker")
    requests = 2 if dynamic else 1
    for row in rows[int(recovery):]:
        if (not row["ok"] or row["text"] != text or row.get("status") != 200
                or row["mode"] != ("js" if dynamic else "static")
                or row.get("retried", False) != dynamic or row["requests"] != requests
                or row.get("proxied_requests") != requests or row.get("worker_peak_kib", 0) <= 0):
            raise RuntimeError(f"{case}: content, mode, proxy or worker assertion failed")
    return {
        "case": case, "run": run, "pages": len(rows), "js": dynamic,
        "elapsed_ms": round((end - start) * 1000, 3),
        "sampled_tree_kib": peak, "polls": polls,
        "max_gap_ms": round(max(max_gap, end - last) * 1000, 3),
        "worker_peak_kib": max(r.get("worker_peak_kib", 0) for r in rows),
        "output_chars": len(raw), "body_chars": sum(len(r.get("text", "")) for r in rows),
        "proxy_hits": len(hits), "exit": proc.returncode,
        "errors": [r["error"] for r in rows if not r["ok"]], "assertions_passed": True,
    }


def summarize(data):
    first = data[0]
    later = sorted(s["elapsed_ms"] for s in data[1:])

    def rank(p):
        return later[math.ceil(len(later) * p) - 1] if later else None

    return {
        "case": first["case"], "pages": first["pages"], "js": first["js"], "runs": len(data),
        "first_ms": first["elapsed_ms"], "later_runs": len(later),
        "later_p50_ms": rank(0.50), "later_p95_ms": rank(0.95),
        "median_ms": round(statistics.median(s["elapsed_ms"] for s in data), 3),
        "sampled_max_tree_mib": round(max(s["sampled_tree_kib"] for s in data) / 1024, 3),
        "max_worker_kib": max(s["worker_peak_kib"] for s in data),
        "max_output_chars": max(s["output_chars"] for s in data),
    }


def limits():
    # Expose what this process can see. Ancestors may impose lower limits.
    root = Path("/sys/fs/cgroup")
    for line in Path("/proc/self/cgroup").read_text().splitlines():
        if line.startswith("0::"):
            relative = Path(line[3:].lstrip("/"))
            if ".." not in relative.parts and (root / relative).is_dir():
                root = root / relative
    values = {}
    for name in ("cpu.max", "memory.max", "memory.swap.max", "cpuset.cpus.effective"):
        try:
            values[name] = (root / name).read_text().strip()
        except OSError:
            values[name] = None
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out", type=Path, help="write JSON containing samples, summaries and environment")
    parser.add_argument("--repeat", type=int, default=5, help="runs per case including first (default 5)")
    parser.add_argument("--profile", choices=("muse", "gemini", "dot"), default="muse")
    opt = parser.parse_args()
    if opt.repeat < 1:
        parser.error("--repeat must be positive")
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        parser.error("Linux pidfd support is required to safely interrupt the test worker")
    results = {
        "environment": {
            "kernel": platform.release(), "arch": platform.machine(), "python": platform.python_version(),
            "affinity_cpus": len(os.sched_getaffinity(0)), "visible_cgroup_v2": limits(),
            "profile": opt.profile, "proxy": "synthetic authenticated loopback",
            "reader_sha256": hashlib.sha256(suite["READER"].read_bytes()).hexdigest(),
            "engine_sha256": runpy.run_path(str(suite["READER"]))["DIGEST"],
        },
        "method": [
            "Fresh Python reader per run. First is first per case, with no filesystem cache flush.",
            "End-to-end wall time includes startup, digest verification and polling. Later percentiles use nearest rank.",
            "Tree sums Linux VmRSS for reader, scheduler and descendants. Shared pages can count twice.",
            "Sampling sleeps 2 ms between scans. Short peaks may be missed. See max_gap_ms per run.",
            "Worker uses engine-reported Linux ru_maxrss. Harness and proxy are outside the reader tree.",
            "Output counts Unicode code points in complete JSONL including newlines. Tokens are not measured.",
            "Each recovery case expects one failure followed by a successful read of another host.",
        ],
        "summary": [], "samples": [],
    }
    checks.setUpClass()
    try:
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": os.defpath, "HTTP_PROXY": checks.proxy, "YIAN_BIN": suite["ENGINE"]}
            for case in CASES:
                data = [measure(env, case, opt.profile, run) for run in range(1, opt.repeat + 1)]
                summary = summarize(data)
                results["samples"].extend(data)
                results["summary"].append(summary)
                print(json.dumps(summary), flush=True)
    finally:
        checks.tearDownClass()
    if opt.out:
        opt.out.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
