import runpy
import unittest
from pathlib import Path
from argparse import Namespace

app = runpy.run_path(str(Path(__file__).resolve().parents[1] / "skills/yian-browser/scripts/read.py"))


def parse(*values, user=True, batch=False):
    opt = Namespace(urls=list(values), user_url=user, batch=batch, timeout=4, chars=1000,
                    expect="", select="", js_if_missing=False)
    return app["parse_input"](opt, None)


class UserURL(unittest.TestCase):
    def test_verified_input_only(self):
        accepted = {"Example.org": "https://example.org/", "www.example.org/help": "https://www.example.org/help",
                    "http://example.org/a?q=b": "http://example.org/a?q=b",
                    "https://example.org/例": "https://example.org/%E4%BE%8B"}
        for raw, expected in accepted.items():
            self.assertEqual(parse(raw)[0][0], expected)
        for raw in ["example", "example.org:81", "https:/bad", "//example.org", "u@a.com",
                    "file://local", "example.org?", "example.org/#query", "example.org/with space",
                    " example.org", "localhost", "a.home.arpa", "x.local", "x.internal", "127.1",
                    "127.0.0.1", "a.invalid", "a.test", "xn--a.org", "a.b/例", "/path", "data:text/plain,a"]:
            with self.subTest(value=raw), self.assertRaises(app["Problem"]):
                parse(raw)
        for args,kw in [(("example.org",),dict(user=False)), (("example.org",),dict(batch=True)),
                        (("a.net","b.org"),{})]:
            with self.assertRaises(app["Problem"]):
                parse(*args,**kw)


if __name__ == "__main__":
    unittest.main()
