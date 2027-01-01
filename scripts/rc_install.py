"""Offline YiAn-Skill RC installer. See README-RC.md in this zip for usage."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import zipfile

SETUP = "ae9a775fd554c88df98c138a676c9dd186b401ae231005163be83dc6d4f90181"
ARCHIVE = "7b2ab237786b3f6043cb386bfdf9f6a13a3b8c55bba1ddbaeeb1c086bad23536"
BINARY = "ba7475010d7bb2bda0a1cc5334c3c6fd0a6db6698966343f31b304fbf86a6932"
READER = "e5aaddd4e72ee95d01281ec0e6d923a193a6d1b5d16a4a63a547531af582f593"


TOOLS = {
    "agent_replay.py": "b89521d3583d5e2a62f891aaea346814a1879ece725ff6bc8232e7eeaa86ef2b",
    "page_scope.py": "3a22db5982c941ab52bbc91361db2cc92810543296b9d0fc2ecd399b25cfdfaf",
    "review_text.py": "81d5cc10cb95a996821eb7e463efcaff88ad4513fbddf2cbee24cef26be273c3",
    "source_evidence.py": "3a2858f68a076816ad5312e7bc21f8aab49b54dd7c22303822c836928a09fb06"
}


def verify(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise SystemExit("RC package checksum mismatch. Stop and verify the outer SHA256SUMS.")
    return data


def main():
    ap = argparse.ArgumentParser(description="YiAn-Skill v0.1.3-rc.2 offline trial, Linux x86_64, new HOME only.")
    ap.add_argument("adapter", choices=["codex", "muse", "claude"])
    ap.add_argument("directory", type=Path, help="A new directory under a trusted parent. Existing paths are refused.")
    args = ap.parse_args()
    if sys.version_info < (3, 10) or platform.system() != "Linux" or platform.machine() not in ("amd64", "x86_64"):
        ap.error("Use Python 3.10 or newer on Linux x86_64.")
    if args.directory.name in ("", ".", ".."):
        ap.error("Choose a new directory.")
    base = args.directory.parent.resolve(strict=True) / args.directory.name
    with zipfile.ZipFile(sys.argv[0]) as package:
        setup = verify(package.read("payload/qa-setup.zip"), SETUP)
        archive = verify(package.read("payload/yian-linux-amd64.tar.gz"), ARCHIVE)
        tools = {name: verify(package.read("tools/" + name), pin) for name, pin in TOOLS.items()}
    try:
        base.mkdir(mode=0o700)
    except FileExistsError:
        ap.error("The path already exists. Use a new directory for every trial.")
    env = os.environ.copy()
    env.pop("YIAN_BIN", None)
    env.update(HOME=str(base), TMPDIR=str(base))
    py = [sys.executable, "-I", "-B"]
    with tempfile.TemporaryDirectory(dir=base) as temp:
        path = Path(temp)
        tar = path / "yian-linux-amd64.tar.gz"
        tar.write_bytes(archive)
        with zipfile.ZipFile(io.BytesIO(setup)) as inner:
            inner.extractall(path)
        result = subprocess.run(py + [str(path / "install.py"), args.adapter, "--archive", str(tar)],
                                cwd=base, env=env, stdout=subprocess.DEVNULL)
        if result.returncode:
            raise SystemExit("Trial failed. Leave this directory unused. Check platform and proxy settings.")
    if args.adapter == "muse":
        skill, prefix = "workspace/custom-skills/yian_browser", "workspace/tools"
    else:
        skill = (".claude" if args.adapter == "claude" else ".agents") + "/skills/yian-browser"
        prefix = ".local/share"
    reader = base / skill / "scripts/read.py"
    verify(reader.read_bytes(), READER)
    verify((base / prefix / "yian-skill/0.2.2-rc.2/yian").read_bytes(), BINARY)
    folder = base / "rc-tools"
    folder.mkdir(mode=0o700)
    for name, data in tools.items():
        (folder / name).write_bytes(data)
    print("YiAn-Skill v0.1.3-rc.2 + YiAn v0.2.2-rc.2 | isolated offline trial")
    print("Trial HOME", base)
    print("Reader", reader)
    print("Keep the normal client HOME unchanged. Follow README-RC.md for the trial command.")


if __name__ == "__main__":
    main()
