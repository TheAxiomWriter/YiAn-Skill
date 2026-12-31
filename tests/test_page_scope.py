"""Local fixture and evidence checks for the F10 page-scope diagnostic."""

import hashlib
import http.client
import json
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import unittest


TOOL = Path(__file__).resolve().parents[1] / "tools" / "page_scope.py"
LIB = runpy.run_path(str(TOOL))


class PinnedPair(unittest.TestCase):
    def test_pin_checks_and_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            supplied, stage = root / "supplied", root / "stage"
            supplied.mkdir()
            stage.mkdir()
            pair = {"binary": b"example binary bytes", "reader": b"example reader bytes"}
            for role, name in (("binary", "yian"), ("reader", "read.py")):
                (supplied / name).write_bytes(pair[role])
            pins = {role: hashlib.sha256(content).hexdigest() for role, content in pair.items()}
            (supplied / "manifest.json").write_text(json.dumps(dict(pins, size=len(pair["binary"]))), encoding="utf-8")
            got = LIB["stage_pair"](supplied, stage)
            self.assertEqual(got, dict(pins, binary_bytes=len(pair["binary"])))
            self.assertEqual((stage / "yian").read_bytes(), pair["binary"])
            self.assertEqual((stage / "read.py").read_bytes(), pair["reader"])

    def test_wrong_pin_is_never_staged_as_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            supplied, stage = root / "supplied", root / "stage"
            supplied.mkdir()
            stage.mkdir()
            (supplied / "yian").write_bytes(b"mismatch")
            (supplied / "read.py").write_bytes(b"reader")
            (supplied / "manifest.json").write_text(
                json.dumps({"binary": "0" * 64, "reader": "1" * 64}), encoding="utf-8",
            )
            with self.assertRaisesRegex(LIB["DiagnosticError"], "binary_digest_mismatch"):
                LIB["stage_pair"](supplied, stage)
            self.assertEqual(list(stage.iterdir()), [])


class FixtureProxy(unittest.TestCase):
    def setUp(self):
        self.auth = "Basic cHJvYmU6Zml4dHVyZQ=="
        self.marker = "local-test-marker"
        self.server = LIB["ScopeProxy"](self.auth)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.thread.join(timeout=2)
        self.server.server_close()

    def request_fixture(self, path, authorization=None, cookie=None, method="GET"):
        headers = {}
        if authorization is not None:
            headers["Proxy-Authorization"] = authorization
        if cookie is not None:
            headers["Cookie"] = cookie
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            target = path if path.startswith("http") else LIB["ORIGIN"] + path
            conn.request(method, target, headers=headers)
            reply = conn.getresponse()
            return reply.status, dict(reply.headers), reply.read()
        finally:
            conn.close()

    def test_same_origin_redirect_and_independent_empty_cookie_observations(self):
        self.server.register("anon-1", self.marker)
        status, headers, body = self.request_fixture("/anon-1/seed", self.auth)
        self.assertEqual((status, headers["Location"], body), (302, "/anon-1/hop", b""))
        self.assertIn("Path=/", headers["Set-Cookie"])
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        status, headers, body = self.request_fixture("/anon-1/hop", self.auth, cookie)
        self.assertEqual((status, body.decode("ascii")), (200, LIB["SEED_TEXT"]))
        self.assertNotIn("Set-Cookie", headers)
        status, headers, body = self.request_fixture("/anon-1/fresh", self.auth)
        self.assertEqual((status, body.decode("ascii")), (200, LIB["FRESH_TEXT"]))
        trace = self.server.trace("anon-1", 3)
        self.assertEqual([x["cookie_state"] for x in trace], ["none", "marker", "none"])
        self.assertEqual([x["status"] for x in trace], [302, 200, 200])
        self.assertTrue(all(x["authorized"] and x["reply_written"] for x in trace))
        self.assertNotIn(self.marker, json.dumps(trace))

    def test_bad_auth_unregistered_destination_and_connect_are_refused(self):
        self.server.register("anon-2", self.marker)
        status, headers, body = self.request_fixture("/anon-2/seed", "Basic invalid")
        self.assertEqual((status, body), (407, b""))
        self.assertNotIn("Set-Cookie", headers)
        self.assertFalse(self.server.trace("anon-2", 1)[0]["authorized"])
        self.assertEqual(self.request_fixture("http://example.test/unrecognized", self.auth)[0], 403)
        self.assertEqual(self.request_fixture("/anon-2/seed", self.auth, method="CONNECT")[0], 405)
        self.assertEqual([event["reason"] for event in self.server.unexpected],
                         ["unrecognized_target", "unexpected_method_or_frame"])

    def test_fresh_route_detects_wrong_cookie_and_named_reuse_is_positive(self):
        self.server.register("anonymous", self.marker)
        self.server.register("named", self.marker, named=True)
        cookie = f"{LIB['COOKIE']}={self.marker}"
        status, _, body = self.request_fixture("/anonymous/fresh", self.auth, cookie)
        self.assertEqual((status, body.decode("ascii")), (200, LIB["WRONG_TEXT"]))
        status, _, body = self.request_fixture("/named/reuse", self.auth, cookie)
        self.assertEqual((status, body.decode("ascii")), (200, LIB["NAMED_TEXT"]))
        bad = self.server.trace("anonymous", 1)[0]
        self.assertEqual(bad["cookie_state"], "marker")


class Inspection(unittest.TestCase):
    def test_controlled_scope_scan_distinguishes_empty_and_marker_residue(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            roots = LIB["make_scope"](base / "isolated")
            marker = b"local-cookie-marker"
            initial = LIB["scope_snapshot"](roots, (marker,))
            self.assertTrue(LIB["empty_snapshot"](initial))
            (roots["state"] / "local_state.json").write_bytes(b"body:" + marker)
            after = LIB["scope_snapshot"](roots, (marker,))
            self.assertFalse(LIB["empty_snapshot"](after))
            self.assertEqual(after["state"]["marker_hits"], 1)
            self.assertTrue(after["state"]["complete"])
            self.assertNotIn(marker.decode("ascii"), json.dumps(after))
            self.assertTrue(all(after[k]["entries"] == 0 for k in ("home", "tmp", "work")))

    def test_scope_scan_keeps_cookie_and_proxy_markers_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.state").write_bytes(b"proxy-authentication-canary")
            info = LIB["scan_root"](root, (b"cookie-canary",), (b"proxy-authentication-canary",))
            self.assertTrue(info["complete"])
            self.assertEqual(info["marker_file_hits"], 0)
            self.assertEqual(info["credential_hits"], 1)
            (root / "positive.state").write_bytes(b'{"cookie":"cookie-canary"}')
            info = LIB["scan_root"](root, (b"cookie-canary",), (b"proxy-authentication-canary",))
            self.assertEqual(info["marker_file_hits"], 1)
            self.assertEqual(info["credential_hits"], 1)

    def test_scan_limit_reports_incomplete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "large").write_bytes(b"x" * (LIB["SCAN_BYTE_LIMIT"] + 1))
            info = LIB["scan_root"](root, (b"marker",))
            self.assertFalse(info["complete"])
            self.assertLessEqual(info["bytes_read"], LIB["SCAN_BYTE_LIMIT"])

    def test_trace_rejects_marker_carry_or_unreaped_launcher(self):
        trace = [{
            "phase": "fresh", "request_ns": 200, "reply_started_ns": 205, "reply_finished_ns": 220,
            "cookie_state": "none", "status": 200, "authorized": True,
            "reply_written": True, "fixture_set_cookie": False, "same_origin_redirect": False,
        }]
        expected = (("fresh", "none", 200),)
        process = {"started_ns": 100, "tree_reaped_ns": 300}
        self.assertTrue(LIB["exact_trace"](trace, expected, process))
        self.assertFalse(LIB["exact_trace"](trace, expected, dict(process, tree_reaped_ns=None)))
        self.assertFalse(LIB["exact_trace"]([dict(trace[0], cookie_state="marker")], expected, process))
        self.assertFalse(LIB["exact_trace"]([dict(trace[0], request_ns=301)], expected, process))

    def test_child_marker_check_records_label_only(self):
        row = {"exit_code": 0, "errors": []}
        marker = b"fixture-secret"
        data = json.dumps({
            "ok": True, "status": 200, "mode": "static", "text": LIB["FRESH_TEXT"],
            "requests": 1, "proxied_requests": 1, "redirects": 0, "final_url": LIB["ORIGIN"] + "/fresh",
        }).encode("utf-8")
        LIB["apply_result_checks"](
            row, {"stdout": data, "stderr": marker}, LIB["FRESH_TEXT"], 1, LIB["ORIGIN"] + "/fresh", (marker,),
        )
        self.assertEqual(row["errors"], ["marker_in_child_output"])
        self.assertNotIn(marker.decode("ascii"), json.dumps(row))

    @unittest.skipUnless(sys.platform == "linux", "requires Linux subreaper")
    def test_linux_observer_reaps_a_small_owned_tree(self):
        LIB["set_subreaper"]()
        code = (
            "import subprocess,sys;"
            "c=subprocess.Popen([sys.executable,'-I','-B','-c','pass']);"
            "c.wait();print('tree done')"
        )
        with tempfile.TemporaryDirectory() as tmp:
            row, out = LIB["observe_process"]([sys.executable, "-I", "-B", "-c", code], {}, tmp)
        self.assertEqual(row["exit_code"], 0)
        self.assertLessEqual(row["leader_exit_ns"], row["tree_reaped_ns"])
        self.assertEqual(row["adopted"], [])
        self.assertEqual(row["errors"], [])
        self.assertEqual(out["stdout"], b"tree done\n")


if __name__ == "__main__":
    unittest.main()
