"""Build the offline trial from a pinned Linux archive and setup ZIP."""
import argparse
from pathlib import Path
import runpy
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "scripts/rc_install.py"


def package(archive, setup, dest):
    pins = runpy.run_path(str(ENTRY))
    verify = pins["verify"]
    files = {
        "__main__.py": ENTRY.read_bytes(),
        "README-RC.md": (ROOT / "docs/RC19.md").read_bytes(),
        "LICENSE": (ROOT / "LICENSE").read_bytes(),
        "payload/qa-setup.zip": verify(setup.read_bytes(), pins["SETUP"]),
        "payload/yian-linux-amd64.tar.gz": verify(archive.read_bytes(), pins["ARCHIVE"]),
    }
    for name, pin in pins["TOOLS"].items():
        files["tools/" + name] = verify((ROOT / "tools" / name).read_bytes(), pin)
    with zipfile.ZipFile(dest, "x") as bundle:
        for name, data in sorted(files.items()):
            item = zipfile.ZipInfo(name)
            item.create_system = 3
            item.external_attr = 0o100644 << 16
            bundle.writestr(item, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("setup", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    package(args.archive, args.setup, args.destination)
