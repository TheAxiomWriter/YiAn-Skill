"""Exercise the installer with a synthetic archive and an isolated home."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


INSTALL = Path(__file__).resolve().parents[1] / "install.py"
ENGINE_FILES = {
    "yian": b"synthetic candidate engine\n",
    "LICENSE": b"test license\n",
    "THIRD_PARTY.txt": b"test notices\n",
    "DEPENDENCIES.md": b"test dependencies\n",
}


class InstallTransaction(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.trial_home = Path(temp.name).resolve()
        self.skill = self.trial_home / ".agents/skills/yian-browser"
        self.slot = self.trial_home / ".local/share/yian-skill/test/yian"
        self.path_engine = self.trial_home / "bin/yian"
        self.path_engine.parent.mkdir()
        self.path_engine.write_bytes(b"original PATH engine\n")
        self.archive = self.trial_home / "candidate.tar.gz"
        with tarfile.open(self.archive, mode="w:gz") as tar:
            for name, contents in ENGINE_FILES.items():
                member = tarfile.TarInfo("yian-portable/" + name)
                member.size = len(contents)
                tar.addfile(member, io.BytesIO(contents))
        self.mod = runpy.run_path(str(INSTALL))["main"].__globals__
        self.mod["ARCHIVE_SHA"] = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.mod["QA_ONLY"] = True
        env = {"HOME": str(self.trial_home), "USERPROFILE": str(self.trial_home),
               "PATH": str(self.path_engine.parent)}
        patches = (
            patch.dict(os.environ, env, clear=True),
            patch("platform.system", return_value="Linux"),
            patch("platform.machine", return_value="x86_64"),
            patch("runpy.run_path", return_value={
                "DIGEST": hashlib.sha256(ENGINE_FILES["yian"]).hexdigest(),
                "home_bin": lambda muse: self.slot,
            }),
        )
        for context in patches:
            context.start()
            self.addCleanup(context.stop)
        doctor = patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0))
        self.doctor = doctor.start()
        self.addCleanup(doctor.stop)

    def install(self, *args):
        command = [str(INSTALL), "codex", "--archive", str(self.archive), *args]
        with patch.object(sys, "argv", command), contextlib.redirect_stdout(io.StringIO()):
            self.mod["main"]()

    def test_existing_skill_conflict_leaves_path_engine_in_use(self):
        self.skill.mkdir(parents=True)
        instructions = self.skill / "SKILL.md"
        instructions.write_bytes(b"previous skill\n")
        with self.assertRaisesRegex(SystemExit, "Existing files differ"):
            self.install()
        self.assertEqual(instructions.read_bytes(), b"previous skill\n")
        self.assertEqual(self.path_engine.read_bytes(), b"original PATH engine\n")
        self.assertFalse(self.slot.parent.exists())
        self.doctor.assert_not_called()

    def test_non_directory_skill_parent_rejected_before_engine_write(self):
        parent = self.trial_home / ".agents"
        parent.write_bytes(b"keep this file\n")
        with self.assertRaisesRegex(SystemExit, "parent is not a directory"):
            self.install()
        self.assertEqual(parent.read_bytes(), b"keep this file\n")
        self.assertFalse((self.trial_home / ".local").exists())
        self.doctor.assert_not_called()

    def test_wrong_archive_and_existing_slot_keep_previous_files(self):
        self.mod["put"](self.slot.parent, {"yian": b"different pinned engine\n"}, "yian")
        with self.assertRaisesRegex(SystemExit, "Existing files differ"):
            self.install()
        self.archive.write_bytes(b"wrong archive\n")
        with self.assertRaisesRegex(SystemExit, "checksum"):
            self.install()
        self.assertEqual(self.slot.read_bytes(), b"different pinned engine\n")
        self.assertFalse(self.skill.exists())
        self.doctor.assert_not_called()

    def test_fresh_install_is_repeatable_and_uses_the_managed_engine(self):
        with patch.dict(os.environ, {"YIAN_REQUIRE_PROXY": "1"}):
            self.install()
            self.install()
        self.assertEqual(self.slot.read_bytes(), ENGINE_FILES["yian"])
        self.assertEqual(self.path_engine.read_bytes(), b"original PATH engine\n")
        self.assertTrue((self.skill / "scripts/read.py").is_file())
        self.assertEqual(self.doctor.call_count, 2)
        args, kwargs = self.doctor.call_args
        self.assertIn("--require-proxy", args[0])
        self.assertEqual(kwargs["env"]["YIAN_BIN"], str(self.slot))

    def test_doctor_failure_rolls_back_new_engine_and_empty_parents(self):
        self.doctor.return_value = subprocess.CompletedProcess([], 1)
        with self.assertRaisesRegex(SystemExit, "YiAn check failed"):
            self.install()
        self.assertFalse((self.trial_home / ".local").exists())
        self.assertFalse(self.skill.exists())
        self.assertEqual(self.path_engine.read_bytes(), b"original PATH engine\n")

    def test_doctor_timeout_keeps_existing_matching_engine(self):
        self.mod["put"](self.slot.parent, ENGINE_FILES, "yian")
        self.doctor.side_effect = subprocess.TimeoutExpired("doctor", 10)
        with self.assertRaises(subprocess.TimeoutExpired):
            self.install()
        self.assertTrue(all((self.slot.parent / name).read_bytes() == contents
                            for name, contents in ENGINE_FILES.items()))
        self.assertFalse(self.skill.exists())

    def test_late_skill_conflict_is_rechecked_and_engine_rolled_back(self):
        def doctor(*args, **kwargs):
            self.skill.mkdir(parents=True)
            (self.skill / "SKILL.md").write_bytes(b"created while checking engine\n")
            return subprocess.CompletedProcess([], 0)

        self.doctor.side_effect = doctor
        with self.assertRaisesRegex(SystemExit, "Existing files differ"):
            self.install()
        self.assertEqual((self.skill / "SKILL.md").read_bytes(), b"created while checking engine\n")
        self.assertFalse((self.trial_home / ".local").exists())

    def test_rollback_preserves_replaced_engine_and_other_files(self):
        replacement = self.slot.with_suffix(".saved")

        def doctor(*args, **kwargs):
            self.slot.rename(replacement)
            self.slot.write_bytes(b"another writer's engine\n")
            return subprocess.CompletedProcess([], 1)

        self.doctor.side_effect = doctor
        with contextlib.redirect_stderr(io.StringIO()) as error:
            with self.assertRaisesRegex(SystemExit, "YiAn check failed"):
                self.install()
        self.assertIn("rollback", error.getvalue())
        self.assertEqual(self.slot.read_bytes(), b"another writer's engine\n")
        self.assertEqual(replacement.read_bytes(), ENGINE_FILES["yian"])
        self.assertFalse(self.skill.exists())

    def test_rollback_preserves_replaced_engine_with_identical_bytes(self):
        original = self.trial_home / "original-engine"

        def doctor(*args, **kwargs):
            self.slot.rename(original)
            self.slot.write_bytes(original.read_bytes())
            return subprocess.CompletedProcess([], 1)

        self.doctor.side_effect = doctor
        with contextlib.redirect_stderr(io.StringIO()) as error:
            with self.assertRaisesRegex(SystemExit, "YiAn check failed"):
                self.install()
        self.assertIn("rollback", error.getvalue())
        self.assertEqual(self.slot.read_bytes(), ENGINE_FILES["yian"])
        self.assertNotEqual(self.slot.stat().st_ino, original.stat().st_ino)

    def test_linked_skill_parent_rejected_before_engine_write(self):
        alternate = self.trial_home / "alternate"
        alternate.mkdir()
        try:
            (self.trial_home / ".agents").symlink_to(alternate, target_is_directory=True)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaisesRegex(SystemExit, "Linked path"):
            self.install()
        self.assertEqual(list(alternate.iterdir()), [])
        self.assertFalse((self.trial_home / ".local").exists())
        self.doctor.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux directory locks")
    def test_second_installer_declines_before_writing(self):
        with self.mod["installation_locks"](self.trial_home, self.trial_home):
            with self.assertRaisesRegex(SystemExit, "Another installation"):
                self.install()
        self.assertFalse((self.trial_home / ".local").exists())
        self.assertFalse(self.skill.exists())
        self.doctor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
