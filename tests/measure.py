"""Linux reader process-tree RSS sample on the offline fixture, with a warm filesystem."""
import json
import os
from pathlib import Path
import runpy
import statistics
import subprocess
import tempfile
import time

suite = runpy.run_path(str(Path(__file__).with_name("test_skill.py")))
checks = suite["Checks"]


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
    return total


def measure(env, count, dynamic):
    target = suite["A"] + ("/dynamic" if dynamic else "/ok")
    args = ["--js-if-missing", "--expect", "Dynamic"] if dynamic else ["--expect", "Example"]
    cmd = [*suite["PY"], str(suite["READER"]), "--require-proxy", *args, "--", *([target] * count)]
    peak = 0
    start = time.monotonic()
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(cmd, env=env, stdout=output, stderr=subprocess.PIPE) as proc:
            while proc.poll() is None:
                peak = max(peak, rss(proc.pid))
                time.sleep(0.002)
            elapsed = time.monotonic() - start
            output.seek(0)
            rows = [json.loads(line) for line in output]
            assert proc.returncode == 0 and len(rows) == count
            assert all(r["ok"] and r["mode"] == ("js" if dynamic else "static") for r in rows)
    return elapsed * 1000, peak / 1024


if __name__ == "__main__":
    checks.setUpClass()
    try:
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": os.defpath, "HTTP_PROXY": checks.proxy, "YIAN_BIN": suite["ENGINE"]}
            for pages, js in ((1, False), (1, True), (20, False)):
                data = [measure(env, pages, js) for _ in range(5)]
                print(json.dumps({"pages": pages, "js": js, "runs": len(data),
                                  "median_ms": round(statistics.median(t for t, _ in data), 1),
                                  "sampled_max_tree_mib": round(max(r for _, r in data), 1)}))
    finally:
        checks.tearDownClass()
