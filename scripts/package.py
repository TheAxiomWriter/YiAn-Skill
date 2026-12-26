#!/usr/bin/env python3
"""Deterministic text-only bundles. No execution environment files are copied."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy
import zipfile

ROOT = Path(__file__).resolve().parents[1]
bundle = runpy.run_path(str(ROOT / "install.py"))["bundle"]
SETUP = (
    "README.md", "README.en.md", "CHANGELOG.md", "LICENSE", "SECURITY.md", "install.py",
    "adapters/muse/skill.yaml", "adapters/muse/SKILL.md",
    "docs/verification.md", "docs/compatibility.md", "docs/banner.svg",
    "docs/muse-test.md", "check_muse.py",
)


def package(out):
    out.mkdir(parents=True, exist_ok=True)
    normal, muse = bundle(), bundle(True)
    setup = {k: (ROOT / k).read_bytes() for k in SETUP}
    setup.update({"skills/yian-browser/" + k: v for k, v in normal.items() if k != "LICENSE"})
    hashes = []
    for name, data, prefix in (("yian-browser", normal, "yian-browser/"),
                               ("yian_browser-muse", muse, "yian_browser/"),
                               ("yian-skill-setup", setup, "")):
        path = out / (name + ".zip")
        with zipfile.ZipFile(path, "w") as z:
            for k, v in sorted(data.items()):
                v.decode("utf-8")
                assert not v.startswith(b"\xef\xbb\xbf") and b"\r" not in v, k
                item = zipfile.ZipInfo(prefix + k)
                item.create_system = 3
                item.external_attr = 0o100644 << 16
                z.writestr(item, v, compress_type=zipfile.ZIP_DEFLATED)
        hashes.append(sha256(path.read_bytes()).hexdigest() + "  " + path.name)
        print(path.name, path.stat().st_size, "bytes")
    (out / "SHA256SUMS.txt").write_bytes(("\n".join(hashes) + "\n").encode())


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--out", type=Path, default=ROOT / "dist")
    package(args.parse_args().out)
