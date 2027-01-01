#!/usr/bin/env python3
"""Install skill files for one client. Only --download contacts the network."""
import argparse
import base64
from contextlib import ExitStack, contextmanager
import hashlib
import http.client
import io
import ipaddress
import os
from pathlib import Path
import platform
import re
import runpy
import ssl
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
ENGINE = "0.2.2-rc.2"
QA_ONLY = True  # Set explicitly by the offline staging step, never by the environment.
ARCHIVE_SHA = "7b2ab237786b3f6043cb386bfdf9f6a13a3b8c55bba1ddbaeeb1c086bad23536"
URL = "https://github.com/TheAxiomWriter/YiAn/releases/download/v" + ENGINE + "/yian-linux-amd64.tar.gz"
FILES = ("SKILL.md", "scripts/read.py", "references/usage.md", "agents/openai.yaml")
CLIENTS = ("codex", "claude", "gemini", "muse-code", "muse", "grok-build", "engine")
MAX_ARCHIVE = 32 * 1024 * 1024
# Installed bytes from v0.1.0 and v0.1.1. Only standard instructions differed.
PREVIOUS = {
    "scripts/read.py": "03e8659b6aed4c16d133258e0aa9f8677e459aed1447f1ee8efdfe51dc4780ff",
    "references/usage.md": "aa1729680a1b723b37747b06258ca5329024dbfa46e69dcc344f58c65bfe9c1c",
    "agents/openai.yaml": "a02f00b526efc0934e60bf4551a2f9cc826d42e6ef9ed9df40ae8930837870ae",
    "LICENSE": "dc36f0b81804747a77335bae5e793b1ac8954627885d470c1e0bdf585f3d463d",
    "skill.yaml": "9dd966a5118fe88347d225c1a42201d7dfa86df1a12e6f586f8b891a45abeb01",
}
INSTRUCTIONS = {
    False: {"f22bc9a0c08e691639c8bbb29f4a65b13d5ca3a27679d297567282676ff113a8",
            "6cd7ea4ebe37faced4182961cf6a9cc709e29b8ef47fcfc14132f28bbec6524d"},
    True: {"96d222c7542c7ea07a811fb8d217334a14d33afe05eeba2834789efa976c823b"},
}
V012 = {
    **PREVIOUS,
    "scripts/read.py": "697c755de22f5d465a402fd77faeb29cc5a2436082d4e3f29c29b3c95d304e30",
    "references/usage.md": "71bd5c9e2da7d916dd8125cba76297cd04150c3c7c58d393f1661e2a3040a4fc",
}
V012_INSTRUCTIONS = {
    False: "f9bea759518b79213446eaeb381e7d39bcd9caf380cf376e764e75a9a54c1b94",
    True: "b77f786870c55b891a2f44b577a0371118709b36105f56fd55b4f7d001bd9e42",
}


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


def require_unlinked(path):
    try:
        if path.resolve() == path and not path.is_symlink() and not any(p.is_symlink() for p in path.parents):
            return
    except RuntimeError:  # A link loop on Python versions before 3.13.
        pass
    raise SystemExit("Linked path inside the selected scope.")


def preflight(directory, files):
    """Inspect a proposed install without creating anything."""
    require_unlinked(directory)
    if not directory.exists():
        parent = next(path for path in directory.parents if path.exists())
        if not parent.is_dir():
            raise SystemExit("A destination parent is not a directory.")
        return False
    if not directory.is_dir():
        raise SystemExit("Destination is not a directory.")
    for name, content in files.items():
        item = directory / name
        require_unlinked(item)
        if item.is_file() and item.stat().st_size == len(content):
            with item.open("rb") as stream:
                if stream.read(len(content) + 1) == content:
                    continue
        raise SystemExit("Existing files differ. Back up the previous version and choose an empty destination.")
    return True


def identity(path):
    info = path.lstat()
    return info.st_dev, info.st_ino


def file_stamp(path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def discard_empty(directory, created):
    try:
        require_unlinked(directory)
        if identity(directory) == created:
            directory.rmdir()
    except (OSError, SystemExit):
        pass  # Keep other writers' directories, files and links.


def discard_engine(directory, created):
    """Roll back only the engine files still owned by this install."""
    original, files, parents = created
    try:
        require_unlinked(directory)
        if identity(directory) != original or {p.name for p in directory.iterdir()} != files.keys():
            raise ValueError
        if any(file_stamp(directory / name) != stamp for name, stamp in files.items()):
            raise ValueError
        for name, stamp in files.items():
            if identity(directory) != original or file_stamp(directory / name) != stamp:
                raise ValueError
            (directory / name).unlink()
        discard_empty(directory, original)
    except FileNotFoundError:
        pass
    except (OSError, SystemExit, ValueError):
        print("New engine files changed or could not be removed during rollback. Review the install directory.",
              file=sys.stderr)
    for parent, stamp in reversed(parents):
        discard_empty(parent, stamp)


def put(directory, files, executable=None, *, rollback=None):
    """Publish a complete directory, optionally track a new engine for rollback."""
    if preflight(directory, files):
        return
    missing = []
    for parent in directory.parents:
        if parent.exists():
            break
        missing.append(parent)
    with ExitStack() as cleanup:
        parents = []
        for parent in reversed(missing):
            require_unlinked(parent)
            try:
                parent.mkdir(mode=0o700)
            except FileExistsError:
                require_unlinked(parent)
                if not parent.is_dir():
                    raise
            else:
                stamp = identity(parent)
                parents.append((parent, stamp))
                cleanup.callback(discard_empty, parent, stamp)
        require_unlinked(directory)
        with tempfile.TemporaryDirectory(dir=directory.parent, ignore_cleanup_errors=True) as temp:
            folder = Path(temp) / "stage"
            folder.mkdir(mode=0o700)
            for name, content in files.items():
                path = folder / name
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                path.write_bytes(content)
                path.chmod(0o700 if name == executable else 0o600)
            if preflight(directory, files):
                return
            if rollback is not None:
                stamps = {name: file_stamp(folder / name) for name in files}
                rollback.callback(discard_engine, directory, (identity(folder), stamps, parents))
            folder.rename(directory)
        cleanup.pop_all()


@contextmanager
def installation_locks(home, scope):
    """Serialize cooperating Linux installers in the same home or project."""
    if sys.platform != "linux":
        yield
        return
    import fcntl
    with ExitStack() as locks:
        for directory in sorted({home, scope}):
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            locks.callback(os.close, fd)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SystemExit("Another installation is using this home or project. Retry after it finishes.") from None
        yield


def installed_file(directory, name):
    item = directory
    for part in Path(name).parts:
        item = item / part
        if item.is_symlink():
            raise SystemExit("Linked skill file or directory.")
    if item.resolve() != item or not item.is_file() or item.stat().st_size > 65536:
        raise SystemExit("Missing or unexpected skill file.")
    return item.read_bytes()


def upgrade_instructions(directory, files, muse):
    """Check the entire managed set before replacing any file. Keep user extras."""
    if directory.is_symlink() or not directory.is_dir():
        raise SystemExit("Expected an existing, unlinked skill directory.")
    directory = directory.resolve(strict=True)
    previous = {name: installed_file(directory, name) for name in files}
    changed = [name for name in files if previous[name] != files[name]]
    if not changed:
        print("Skill files already match this release.")
        return
    # Match one complete release, never a mix of individually known files.
    hashes = {name: hashlib.sha256(old).hexdigest() for name, old in previous.items()}
    instructions = hashes.pop("SKILL.md")
    if not ((instructions in INSTRUCTIONS[muse] and all(PREVIOUS[k] == v for k, v in hashes.items()))
            or (instructions == V012_INSTRUCTIONS[muse] and all(V012[k] == v for k, v in hashes.items()))):
        raise SystemExit("Unrecognized or edited skill files. No changes made.")
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        for name in changed:
            for kind, data in (("new", files), ("old", previous)):
                staged = Path(temp) / kind / name
                staged.parent.mkdir(parents=True, exist_ok=True)
                staged.write_bytes(data[name])
                staged.chmod(stat.S_IMODE((directory / name).stat().st_mode) & 0o777)
        replaced = []
        try:
            for name in changed:
                if installed_file(directory, name) != previous[name]:
                    raise SystemExit("Skill files changed during upgrade.")
                (Path(temp) / "new" / name).replace(directory / name)
                replaced.append(name)
        except (OSError, SystemExit, KeyboardInterrupt):
            for name in reversed(replaced):
                if installed_file(directory, name) == files[name]:
                    (Path(temp) / "old" / name).replace(directory / name)
            raise
    print("Updated skill files. Check the new engine before starting a new client session.")


class SecureRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise SystemExit("Expected an HTTPS release URL.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def excluded(target, rules):
    """Match NO_PROXY against the hostname or literal IP, without resolving DNS."""
    host = target.hostname.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if host == "localhost" or (ip and ip.is_loopback):
        return True
    for rule in rules.lower().split(","):
        rule = rule.strip()
        if rule == "*":
            return True
        if "/" in rule:
            if ip and ip in ipaddress.ip_network(rule, strict=False):
                return True
            continue
        if not rule:
            continue
        if rule.count(":") == 1 or "]:" in rule:
            rule, port = rule.rsplit(":", 1)
            if port != str(target.port or 443):
                continue
        if ip:
            try:
                if ip == ipaddress.ip_address(rule.strip("[]")):
                    return True
            except ValueError:
                pass
        else:
            suffix = rule.removeprefix("*.").lstrip(".").rstrip(".")
            if host.endswith("." + suffix) or (host == suffix and not rule.startswith((".", "*."))):
                return True
    return False


def host_requires_proxy():
    policy = os.getenv("YIAN_REQUIRE_PROXY", "")
    if policy not in ("", "0", "1"):
        raise SystemExit("Invalid YIAN_REQUIRE_PROXY. Use 1, 0 or an empty value.")
    return policy == "1"


class ReleaseProxy(urllib.request.ProxyHandler):
    """Replace urllib's automatic proxy selection on every HTTPS hop."""

    def __init__(self, required):
        super().__init__({})
        self.required = host_requires_proxy() or required
        self.rules = os.getenv("no_proxy") or os.getenv("NO_PROXY", "")
        raw = os.getenv("https_proxy") or os.getenv("HTTPS_PROXY", "")
        self.address = self.auth = None
        if not raw:
            return
        raw = raw.strip()
        if "://" not in raw:
            raw = "http://" + raw
        try:
            endpoint = urllib.parse.urlsplit(raw)
            if endpoint.scheme == "https":
                raise SystemExit("TLS proxy downloads are unsupported. Use an approved --archive.")
            if (endpoint.scheme != "http" or not endpoint.hostname or not endpoint.hostname.isascii()
                    or endpoint.port == 0 or endpoint.netloc.endswith(":") or "%" in endpoint.hostname
                    or endpoint.path not in ("", "/") or len(raw) > 16384
                    or any(c in raw for c in "\r\n\t \\?#")):
                raise ValueError
            self.address = endpoint.netloc.rsplit("@", 1)[-1]
            if endpoint.port is None:
                self.address += ":80"
            if endpoint.username is not None:
                if re.search(r"%(?![a-fA-F0-9]{2})", endpoint.netloc):
                    raise ValueError
                user = urllib.parse.unquote(endpoint.username, errors="strict")
                password = urllib.parse.unquote(endpoint.password or "", errors="strict")
                if ":" in user or any(not c.isprintable() for c in user + password):
                    raise ValueError
                self.auth = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
        except ValueError:
            raise SystemExit("Invalid HTTPS proxy configuration. Use --archive for offline setup.") from None

    def https_open(self, req):
        if not self.address or excluded(urllib.parse.urlsplit(req.full_url), self.rules):
            if self.required:
                raise SystemExit("This installation requires the system HTTPS proxy. Use --archive for offline setup.")
            return None
        req.set_proxy(self.address, "http")
        if self.auth:
            req.add_unredirected_header("Proxy-Authorization", "Basic " + self.auth)
        return None


def install_engine(archive, reader, target_bin, muse, *, rollback=None):
    if archive:
        stream = archive.open("rb")
    else:
        opener = urllib.request.build_opener(SecureRedirects(), ReleaseProxy(muse))
        stream = opener.open(URL, timeout=30)
    with stream:
        raw = stream.read(MAX_ARCHIVE + 1)
    if len(raw) > MAX_ARCHIVE:
        raise SystemExit("Archive exceeds size limit. Nothing extracted.")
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
    put(target_bin.parent, files, "yian", rollback=rollback)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("client", choices=CLIENTS)
    parser.add_argument("--project", type=Path, help="install skill into an existing project instead of user scope")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--download", action="store_true", help="fetch the pinned Linux release from GitHub")
    group.add_argument("--archive", type=Path, help="use a local yian-linux-amd64.tar.gz")
    group.add_argument("--skill-only", action="store_true", help="skip the Linux engine check")
    group.add_argument("--upgrade", action="store_true", help="update unmodified 0.1.0, 0.1.1 or 0.1.2 files offline")
    opt = parser.parse_args()
    if QA_ONLY and opt.download:
        raise SystemExit("Offline QA pair. Use the matching local archive in a separate HOME.")
    require_proxy = host_requires_proxy() or opt.client == "muse"
    if opt.client in ("muse", "grok-build", "engine") and opt.project:
        parser.error("this target uses a user-level installation")
    if opt.client == "engine" and (opt.skill_only or opt.upgrade):
        parser.error("engine does not accept --skill-only or --upgrade")
    if not (opt.skill_only or opt.upgrade):
        if platform.system() != "Linux" or platform.machine() not in ("x86_64", "amd64"):
            parser.error("run in Linux x86_64, or use --skill-only to install instructions")
    home = Path.home().resolve(strict=True)
    scope = opt.project.resolve(strict=True) if opt.project else home
    if not scope.is_dir():
        parser.error("project directory required")
    with installation_locks(home, scope):
        apply_setup(opt, home, scope, require_proxy)


def apply_setup(opt, home, scope, require_proxy):
    folder = ".claude" if opt.client == "claude" else ".agents"
    target = scope / folder / "skills" / "yian-browser"
    if opt.client == "muse":
        target = home / "workspace" / "custom-skills" / "yian_browser"
    data = bundle(opt.client == "muse") if opt.client != "engine" else None
    if opt.upgrade:
        require_unlinked(target)
        # A QA build can share the release's display version and engine path.
        # The instructions-only upgrader must not strand the working reader.
        if QA_ONLY and installed_file(target, "scripts/read.py") != data["scripts/read.py"]:
            raise SystemExit("Cannot switch engine pins in place. Use a separate QA HOME.")
        upgrade_instructions(target, data, opt.client == "muse")
        return
    if data is not None:
        preflight(target, data)
    with ExitStack() as rollback:
        if not opt.skill_only:
            reader = runpy.run_path(str(SKILL / "scripts" / "read.py"))
            target_bin = reader["home_bin"](opt.client == "muse")
            env = os.environ.copy()
            if opt.download or opt.archive:
                if env.get("YIAN_BIN") and Path(env["YIAN_BIN"]) != target_bin:
                    raise SystemExit("YIAN_BIN overrides installation. Unset it for managed setup.")
                try:
                    target_bin = home / target_bin.relative_to(Path.home())
                except ValueError:
                    raise SystemExit("Engine destination escapes home.") from None
                require_unlinked(target_bin)
                if opt.archive or not target_bin.exists():
                    install_engine(opt.archive, reader, target_bin, opt.client == "muse", rollback=rollback)
            if target_bin.exists():
                env.setdefault("YIAN_BIN", str(target_bin))
            elif opt.client == "muse" and not env.get("YIAN_BIN"):
                raise SystemExit("Use --archive, --download or an explicit YIAN_BIN for Muse setup.")
            cmd = [sys.executable, "-I", "-B", str(SKILL / "scripts" / "read.py"), "--doctor"]
            if require_proxy:
                cmd.append("--require-proxy")
            if subprocess.run(cmd, check=False, timeout=10, env=env).returncode != 0:
                raise SystemExit("YiAn check failed. See README for setup options.")
        if data is not None:
            put(target, data)
        rollback.pop_all()
    if data is None:
        return
    print("Skill directory:", target)
    print("Open a new client session and check skill discovery.")
    if opt.skill_only:
        print("Engine and connectivity not checked.")


def setup_error(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return "Proxy authentication failed." if exc.code == 407 else "Release download failed (HTTP)."
    cause = getattr(exc, "reason", exc)
    if isinstance(cause, FileNotFoundError):
        return "Archive or required setup file not found."
    if isinstance(cause, PermissionError):
        return "Permission denied during setup."
    if isinstance(cause, ssl.SSLError):
        return "TLS connection or certificate verification failed."
    if isinstance(cause, (TimeoutError, subprocess.TimeoutExpired)):
        return "Setup timed out."
    if isinstance(cause, OSError) and str(cause).startswith("Tunnel connection failed: 407"):
        return "Proxy authentication failed."
    if isinstance(exc, (urllib.error.URLError, http.client.HTTPException)):
        return "Release download failed. Check proxy and network policy or use --archive."
    return "Setup failed. Check local files and installation settings."


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer required.")
    try:
        main()
    except (OSError, ValueError, tarfile.TarError, subprocess.TimeoutExpired, http.client.HTTPException) as exc:
        sys.exit(setup_error(exc))
