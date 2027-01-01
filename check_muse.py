#!/usr/bin/env python3
"""Check an installed Muse adapter locally. --install is offline, --public is opt-in."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
TARGET = Path.home() / "workspace" / "custom-skills" / "yian_browser"
PYTHON = [sys.executable, "-I", "-B"]
ARCHIVE = ROOT / "yian-linux-amd64.tar.gz"


def check(opt, report):
    install = ROOT / "install.py"
    if opt.install:
        if not ARCHIVE.is_file():
            report["error"] = "archive_missing"
            return False
        process = subprocess.run([*PYTHON, str(install), "muse", "--archive", str(ARCHIVE)],
                                 capture_output=True, timeout=30)
        report["install_exit"] = process.returncode
        if process.returncode:
            report["error"] = "setup_failed"
            for msg, code in ((b"Existing files differ", "existing_files_differ"),
                              (b"checksum mismatch", "archive_mismatch"),
                              (b"YIAN_BIN overrides", "engine_override"),
                              (b"run in Linux", "linux_amd64_required")):
                if msg in process.stderr:
                    report["error"] = code
            return False
    files = runpy.run_path(str(install))["bundle"](True)
    report["files_match"] = all(
        (TARGET / name).is_file() and not (TARGET / name).is_symlink()
        and (TARGET / name).stat().st_size == len(data) and (TARGET / name).read_bytes() == data
        for name, data in files.items()
    )
    if not report["files_match"]:
        report["error"] = "missing_or_changed_skill"
        return False

    def run(*args):
        before = time.monotonic()
        result = subprocess.run([*PYTHON, str(TARGET / "scripts/read.py"), *args],
                                capture_output=True, timeout=25)
        report["exit"] = result.returncode
        report["elapsed_ms"] = round((time.monotonic() - before) * 1000)
        return json.loads(result.stdout)

    info = run("--doctor")
    if not info["ok"]:
        report["error"] = info["error"]
        return False
    report.update(engine=info["version"], sha256_verified=info["sha256_verified"],
                  https_proxy=info["proxy"]["https"])
    if not opt.public:
        return True
    report["public_check"] = True
    page = run("--require-proxy", "--expect", "documentation examples", "--", "https://example.com/")
    for name in ("status", "requests", "proxied_requests", "error", "worker_peak_kib"):
        if name in page:
            report[name] = page[name]
    report["hit"] = "documentation examples" in page.get("text", "").lower()
    return (page["ok"] and report["exit"] == 0 and page.get("status") == 200 and report["hit"]
            and page.get("requests", 0) == page.get("proxied_requests", -1) > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--install", action="store_true", help="install from a local release archive first")
    parser.add_argument("--public", action="store_true", help="also check example.com via the system proxy")
    opt = parser.parse_args()
    result = {"skill": "0.1.3-rc.2", "public_check": False, "discovery_tested": False}
    try:
        result["ok"] = check(opt, result)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        result.update(ok=False, error="check_failed")
    print(json.dumps(result, separators=(",", ":")))
    return int(not result["ok"])


if __name__ == "__main__":
    sys.exit(main())
