#!/usr/bin/env python3
"""Install skill files for one client. Only --download contacts the network."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import platform
import runpy
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "skills" / "yian-browser"
ENGINE = "0.2.0"
ARCHIVE_SHA = "08790c553e2c4d58d3c95cd6dc888abf98358e639cf284405f09deba993f96d7"
URL = "https://github.com/TheAxiomWriter/YiAn/releases/download/v" + ENGINE + "/yian-linux-amd64.tar.gz"
FILES = ("SKILL.md", "scripts/read.py", "references/usage.md", "agents/openai.yaml")
CLIENTS = ("codex", "claude", "gemini", "muse-code", "muse", "grok-build", "engine")
PREVIOUS_INSTRUCTIONS = "f22bc9a0c08e691639c8bbb29f4a65b13d5ca3a27679d297567282676ff113a8"


def bundle(muse=False):
    """Use an allowlist. Source checkouts and release packages use the same files."""
    data = {f: (SKILL / f).read_bytes() for f in FILES}
    data["LICENSE"] = (ROOT / "LICENSE").read_bytes()
    if muse:
        adapter = ROOT / "adapters" / "muse"
        del data["agents/openai.yaml"]
        data["skill.yaml"] = (adapter / "skill.yaml").read_bytes()
        data["SKILL.md"] = (adapter / "SKILL.md").read_bytes().replace(
            b"(../../skills/yian-browser/references/usage.md)", b"(references/usage.md)")
    return data


def put(directory, files, executable=None):
    """Publish a complete directory or leave the previous copy alone."""
    if directory.is_symlink():
        raise SystemExit("Refusing a symlink as installation destination.")
    if directory.exists():
        if not directory.is_dir():
            raise SystemExit("Destination is not a directory.")
        for name, content in files.items():
            item = directory / name
            if item.is_symlink() or not item.is_file() or item.read_bytes() != content:
                raise SystemExit("Existing files differ. Back up the previous version and choose an empty destination.")
        return
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
        folder = Path(temp) / "stage"
        folder.mkdir(mode=0o700)
        for name, content in files.items():
            path = folder / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_bytes(content)
            path.chmod(0o700 if name == executable else 0o600)
        folder.rename(directory)


def upgrade_instructions(directory, files, muse):
    """Only the official standard SKILL.md changed between 0.1.0 and 0.1.1."""
    if not directory.is_dir() or directory.resolve() != directory.absolute():
        raise SystemExit("Expected an existing skill directory without symlinks.")
    previous = None
    for name, current in files.items():
        item = directory / name
        if item.resolve() != item or not item.is_file():
            raise SystemExit("Missing or linked skill file. No changes made.")
        if item.stat().st_size > max(len(current), 4096):
            raise SystemExit("Unexpected skill file size. No changes made.")
        old = item.read_bytes()
        if old == current:
            continue
        if muse or name != "SKILL.md" or hashlib.sha256(old).hexdigest() != PREVIOUS_INSTRUCTIONS:
            raise SystemExit("Unrecognized or edited skill files. No changes made.")
        previous = old
    if previous is None:
        print("Skill files already match this release.")
        return
    dest = directory / "SKILL.md"
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        staged = Path(temp) / "SKILL.md"
        staged.write_bytes(files["SKILL.md"])
        staged.chmod(stat.S_IMODE(dest.stat().st_mode) & 0o777)
        if dest.resolve() != dest or dest.read_bytes() != previous:
            raise SystemExit("Instructions changed during upgrade. No changes made.")
        staged.replace(dest)
    print("Updated standard SKILL.md. Start a new client session.")


class SecureRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise SystemExit("Expected an HTTPS release URL.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class RequireProxy(urllib.request.BaseHandler):
    """Reject missing or excluded HTTPS proxies before opening any release URL."""

    def https_request(self, req):
        proxies = urllib.request.getproxies_environment()
        endpoint = urllib.parse.urlsplit(proxies.get("https", ""))
        if (endpoint.scheme not in ("http", "https") or not endpoint.hostname
                or urllib.request.proxy_bypass_environment(req.host, proxies)):
            raise SystemExit("Muse requires the system HTTPS proxy. Use --archive for offline setup.")
        return req


def install_engine(archive, reader, target_bin, muse):
    if archive:
        stream = archive.open("rb")
    else:
        handlers = [SecureRedirects()]
        if muse:
            handlers.append(RequireProxy())
        stream = urllib.request.build_opener(*handlers).open(URL, timeout=30)
    with stream:
        raw = stream.read(8 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != ARCHIVE_SHA:
        raise SystemExit("Release checksum mismatch. Nothing extracted.")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for name in ("yian", "LICENSE", "THIRD_PARTY.txt", "DEPENDENCIES.md"):
            member = tar.getmember("yian-portable/" + name)
            if not member.isfile():
                raise SystemExit("Unexpected archive member.")
            files[name] = tar.extractfile(member).read()
    if hashlib.sha256(files["yian"]).hexdigest() != reader["DIGEST"]:
        raise SystemExit("Unexpected executable checksum.")
    put(target_bin.parent, files, "yian")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("client", choices=CLIENTS)
    parser.add_argument("--project", type=Path, help="install skill into an existing project instead of user scope")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--download", action="store_true", help="fetch the pinned Linux release from GitHub")
    group.add_argument("--archive", type=Path, help="use a local yian-linux-amd64.tar.gz")
    group.add_argument("--skill-only", action="store_true", help="skip the Linux engine check")
    group.add_argument("--upgrade", action="store_true", help="update unmodified 0.1.0 skill files offline")
    opt = parser.parse_args()
    if opt.client in ("muse", "grok-build", "engine") and opt.project:
        parser.error("this target uses a user-level installation")
    if opt.client == "engine" and (opt.skill_only or opt.upgrade):
        parser.error("engine does not accept --skill-only or --upgrade")
    home = Path.home()
    scope = opt.project.resolve(strict=True) if opt.project else home
    if not scope.is_dir():
        parser.error("project directory required")
    folder = ".claude" if opt.client == "claude" else ".agents"
    target = scope / folder / "skills" / "yian-browser"
    if opt.client == "muse":
        target = home / "workspace" / "custom-skills" / "yian_browser"
    if opt.client != "engine" and not target.resolve().is_relative_to(scope.resolve()):
        raise SystemExit("Destination escapes the selected scope.")
    data = bundle(opt.client == "muse") if opt.client != "engine" else None
    if opt.upgrade:
        upgrade_instructions(target, data, opt.client == "muse")
        return
    if not opt.skill_only:
        if platform.system() != "Linux" or platform.machine() not in ("x86_64", "amd64"):
            parser.error("run in Linux x86_64, or use --skill-only to install instructions")
        reader = runpy.run_path(str(SKILL / "scripts" / "read.py"))
        target_bin = reader["home_bin"](opt.client == "muse")
        env = os.environ.copy()
        if opt.download or opt.archive:
            if not target_bin.resolve().is_relative_to(home.resolve()):
                raise SystemExit("Engine destination escapes home.")
            if os.getenv("YIAN_BIN") and Path(os.environ["YIAN_BIN"]) != target_bin:
                raise SystemExit("YIAN_BIN overrides installation. Unset it for managed setup.")
            if opt.archive or not target_bin.exists():
                install_engine(opt.archive, reader, target_bin, opt.client == "muse")
        if target_bin.exists():
            env.setdefault("YIAN_BIN", str(target_bin))
        elif opt.client == "muse" and not env.get("YIAN_BIN"):
            raise SystemExit("Use --archive, --download or an explicit YIAN_BIN for Muse setup.")
        cmd = [sys.executable, "-I", "-B", str(SKILL / "scripts" / "read.py"), "--doctor"]
        if opt.client == "muse":
            cmd.append("--require-proxy")
        if subprocess.run(cmd, check=False, timeout=10, env=env).returncode != 0:
            raise SystemExit("YiAn check failed. See README for setup options.")
    if opt.client == "engine":
        return
    put(target, data)
    print("Skill directory:", target)
    print("Open a new client session and check skill discovery.")
    if opt.skill_only:
        print("Engine and connectivity not checked.")


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer required.")
    try:
        main()
    except (OSError, ValueError, tarfile.TarError, subprocess.TimeoutExpired, urllib.error.URLError):
        sys.exit("Setup failed. Check file access, proxy policy and network, or use --archive.")
