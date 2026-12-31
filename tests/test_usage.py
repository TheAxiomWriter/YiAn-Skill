"""Local accounting checks with the real reader, plus offline unknown-attempt checks."""
from pathlib import Path
import json
import runpy
import unittest

base = Path(__file__).resolve().parent
app = runpy.run_path(str(base.parent / "skills/yian-browser/scripts/read.py"))
fixture = runpy.run_path(str(base / "test_skill.py"))


class Unknown(unittest.TestCase):
    def test_bad_attempt_and_skip(self):
        u = app["Usage"](2)
        f = {"ok": False, "error": "cli_crash"}
        first = u.line(f, [{"requests": "unknown"}], False)
        last = u.line({"ok": False, "error":"skipped"},[],True)
        t = json.loads(last)["task_usage"]
        self.assertEqual([t[k] for k in ("failed","skipped","unknown_attempts","attempts")], [1,1,1,1])
        self.assertEqual(t["skill_bytes"],len((first+last).encode()))


class Records(unittest.TestCase):
    setUpClass = classmethod(fixture["Checks"].setUpClass.__func__)
    tearDownClass = classmethod(fixture["Checks"].tearDownClass.__func__)
    setUp = fixture["Checks"].setUp
    call = fixture["Checks"].call

    def check(self, *args, code=0):
        raw = self.call("--records",*args,code=code)
        rows = []
        for line in raw.splitlines(keepends=True):
            row = json.loads(line)
            self.assertEqual(row["trust"],"untrusted")
            usage = row["usage"]
            self.assertEqual(usage["skill_bytes"],len(line.encode()))
            self.assertEqual(usage["skill_codepoints"],len(line))
            for a in usage["attempts"]:
                self.assertGreaterEqual(a["cli_bytes"],a["cli_codepoints"])
                self.assertGreater(a["cli_codepoints"],0)
            self.assertEqual(usage["model_tokens"],"unknown")
            rows.append(row)
        t=rows[-1]["task_usage"]
        self.assertEqual((t["skill_bytes"],t["skill_codepoints"]),(len(raw.encode()),len(raw)))
        self.assertEqual(len(fixture["HITS"]),t["known_requests"])
        return rows,t

    def test_retry(self):
        rows,t=self.check("--js-if-missing","--expect","Dynamic","--","http://a.test/dynamic")
        self.assertEqual(t["attempts"],2)
        self.assertEqual([x["ok"] for x in rows[0]["usage"]["attempts"]],[False,True])

    def test_redirect_and_skip(self):
        rows,t=self.check("http://a.test/redirect","http://b.test/ok",code=1)
        self.assertEqual(rows[0]["route"]["followed_redirects"],1)
        self.assertEqual(rows[0]["route"]["refusal"],"rate_limited")
        self.assertEqual(rows[1]["route"]["followed_redirects"],"unknown")
        self.assertEqual((t["inputs"],t["attempts"],t["known_requests"],t["failed"],t["skipped"]),(2,1,2,1,1))

    def test_no_risk_inference(self):
        for key in ["https_downgrade","cross_origin_redirect","redirect_refused","redirect_limit"]:
            self.assertEqual(app["route_facts"]({"detail":key})["refusal"],key)
        self.assertEqual(app["route_facts"]({"ok":True})["reputation"], "not_checked")

    def test_data_only(self):
        rows,t=self.check("--chars","200","--","http://a.test/big","http://a.test/instructions")
        self.assertEqual(t["known_requests"],2)
        self.assertEqual(rows[0]["coverage"],"incomplete")
        self.assertIn("/unexpected", rows[1]["text"])
        self.assertNotIn("actions",rows[1])
        self.assertEqual(t["succeeded"],2)


if __name__ == "__main__":
    unittest.main()
