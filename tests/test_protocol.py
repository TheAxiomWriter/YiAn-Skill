"""One engine frame per Skill invocation. No network or installation."""
import argparse
from pathlib import Path
import runpy
import unittest

module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "skills/yian-browser/scripts/read.py"))
decode, compact, error = (module[k] for k in ("decode_frame", "compact", "Problem"))


class Protocol(unittest.TestCase):
    def test_redirect_detail_is_bounded(self):
        for label in ("HTTPS downgrade refused", "https_downgrade"):
            row = compact(dict(ok=False, url="https://a.test/", detail=label), None)
            self.assertEqual(row["detail"], "https_downgrade")
        self.assertNotIn("detail", compact(dict(ok=False, url="https://a.test/", detail="arbitrary"), None))

    def test_bad_frames(self):
        ok = b'{"ok":true,"url":"https://example.org","text":"OK"}'
        self.assertTrue(decode(ok+b"\n", 0)["ok"])
        for raw, rc in [(ok,0),(ok+b"\n",1),(b'{"ok":false,"url":"url"}\n',0),
                        (b"{}\n",0),(b"["+ok+b"]\n",0),(ok+b"\n"+ok+b"\n",0),
                        (ok[:-1],0),(ok[:-1]+b',"kind":"future"}\n',0)]:
            with self.subTest(raw=raw, rc=rc), self.assertRaises(error):
                decode(raw, rc)

    def test_documents(self):
        opt = argparse.Namespace(outline=True, section=None, expect="", chars=500, links=False)
        page = dict(ok=True, url="https://example.org/?q=test", content_sha256="a"*64,
                    outline=[dict(index=1, level=2, title="Heading")])
        row = compact(page, opt)
        self.assertNotIn("text", row)
        self.assertEqual(row["url"], "https://example.org/")
        for data in [dict(page, text="x"),dict(page,outline=[]),dict(page,content_sha256=""),
                     dict(page,outline=[dict(index=True,level=1,title="Heading")])]:
            with self.assertRaises(error):
                compact(data,opt)
        page.pop("outline")
        opt.outline=False
        opt.section=1
        opt.if_content_sha256="a"*64
        self.assertEqual(compact(dict(page,text="text"),opt)["kind"],"section")
        self.assertFalse(compact(page,opt)["ok"])
        with self.assertRaisesRegex(error,"content_changed"):
            compact(dict(page,content_sha256="b"*64,text="text"),opt)
        opt.section=None
        with self.assertRaises(error):
            compact(dict(page,text="text"),opt)

if __name__ == "__main__":
    unittest.main()
