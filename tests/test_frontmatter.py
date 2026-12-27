"""Check the portable format in source and release ZIPs. PyYAML is test-only."""
from pathlib import Path
import re
import runpy
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/yian-browser/SKILL.md"
# https://agentskills.io/specification#frontmatter
FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}


class UniqueKeys(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        values = super().construct_mapping(node, deep=deep)
        if len(values) != len(node.value):
            raise ValueError("duplicate YAML key")
        return values


def validate(text):
    lines = text.splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError("missing frontmatter delimiters")
    end = lines.index("---", 1)
    data = yaml.load("\n".join(lines[1:end]), Loader=UniqueKeys)
    if not isinstance(data, dict):
        raise ValueError("expected a YAML mapping")
    extra = data.keys() - FIELDS
    if extra:
        raise ValueError(f"unsupported top-level fields: {extra}")
    name = data.get("name")
    if (name != SKILL.parent.name or len(name) > 64
            or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)):
        raise ValueError("invalid name or directory mismatch")
    if "description" not in data:
        raise ValueError("missing description")
    for key, value in data.items():
        if key == "metadata":
            if not isinstance(value, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
                raise ValueError("metadata must map strings to strings")
        elif not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} must be a nonempty string")
    if len(data["description"]) > 1024 or len(data.get("compatibility", "")) > 500:
        raise ValueError("description or compatibility is too long")


class Frontmatter(unittest.TestCase):
    def test_standard_source_and_archives(self):
        source = SKILL.read_bytes()
        validate(source.decode("utf-8"))
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            runpy.run_path(str(ROOT / "scripts/package.py"))["package"](out)
            for archive, prefix in (("yian-browser", ""), ("yian-skill-setup", "skills/")):
                with self.subTest(archive=archive), ZipFile(out / (archive + ".zip")) as z:
                    self.assertEqual(z.read(prefix + "yian-browser/SKILL.md"), source)
            # Ordinary Muse uses its own manifest alongside plain Markdown.
            with ZipFile(out / "yian_browser-muse.zip") as z:
                self.assertTrue(z.read("yian_browser/SKILL.md").startswith(b"# "))
                manifest = yaml.load(z.read("yian_browser/skill.yaml"), Loader=UniqueKeys)
                self.assertEqual(manifest["name"], "yian_browser")

    def test_optional_fields_and_multiline_text(self):
        validate("---\nname: yian-browser\ndescription: |\n  Read a URL.\n  Extract text.\n"
                 "license: MIT\ncompatibility: Linux\nallowed-tools: Read\n"
                 "metadata:\n  hooks: documentation\n---\n# Body\nhooks: example")

    def test_invalid_headers(self):
        start = "---\nname: yian-browser\n"
        valid = start + "description: Read a URL.\n"
        for header in (valid + "hooks: {}\n", valid + "context: fork\n", valid + "license: [MIT]\n",
                       valid + "description: duplicate\n", valid + "metadata: {key: 42}\n",
                       valid + "compatibility: " + "x" * 501 + "\n", start,
                       start + "description: " + "x" * 1025 + "\n", start + "description: '  '\n",
                       valid.replace("yian-browser", "other"), valid + "bad: [\n", ""):
            with self.subTest(header=header[:100]), self.assertRaises((ValueError, yaml.YAMLError)):
                validate(header + "---\n# Body")
        with self.assertRaises(ValueError):
            validate(valid)


if __name__ == "__main__":
    unittest.main(verbosity=2)
