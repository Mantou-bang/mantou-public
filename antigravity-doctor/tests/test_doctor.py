"""Synthetic, local fixtures only. No installation, account or network required."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))
import agy_doctor as doctor


def example():
    return {
        "app": {"state": "google", "version": "2.40.0", "product": True},
        "server": {"state": "google"}, "patcher": ["1.3.8"], "running": False,
    }


class Diagnostics(unittest.TestCase):
    def test_latest_attempt_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "main.log").write_text(
                "Starting app (v2.38.0)\nStarting app (v2.40.0)\nStarting app (v2.40.0)"
            )
            (folder / "language_server.log").write_text(
                "Language server version: 2.40.0\n"
                "[auth-login] attempt=4 step=started\n"
                "[auth-login] attempt=4 step=code_exchanged code=PRIVATE\n"
                'refusal="not currently available in your location" name@example.org\n'
                "[auth-login] attempt=4 done failure_kind=license_required\n"
            )
            data = doctor.report(example(), folder)
            self.assertEqual(data["status"], "LOCATION_NOT_ELIGIBLE")
            self.assertEqual(data["step"], "code_exchanged")
            self.assertEqual(data["previous_launch"], "2.38.0")
            self.assertTrue(data["known_version_pair"])
            self.assertNotIn("PRIVATE", json.dumps(data))
            self.assertNotIn("@", json.dumps(data))
            self.assertNotIn(str(folder), json.dumps(data))

    def test_latest_attempt_overrides_old_rejection(self):
        result = doctor.classify(
            "LOCATION_NOT_ELIGIBLE\n[auth-login] attempt=2 step=started\n"
            "[auth-login] attempt=2 done success=true last_step=code_exchanged", None)
        self.assertEqual(result["status"], "LOGIN_COMPLETED")

    def test_restart_removes_old_error(self):
        self.assertEqual(doctor.classify(
            "LOCATION_NOT_ELIGIBLE\nStarting language server process\n"
            "Language server version: 2.40.0\n", "2.40.0")["status"], "UNKNOWN")

    def test_version_mismatch(self):
        result = doctor.classify("Language server version: 2.36.0\nHTTP 403", "2.40.0")
        self.assertEqual(result["status"], "VERSION_MISMATCH")

    def test_separate_failure_cases(self):
        pairs = [
            ("", "NO_LOG"),
            ("ERROR: logging before google.Init: idle", "UNKNOWN"),
            ("PERMISSION_DENIED (code 403)", "PERMISSION_DENIED"),
            ("HTTP 403 Your location is not eligible", "LOCATION_NOT_ELIGIBLE"),
            ("[auth-login] done failure_kind=license_required", "LICENSE_REQUIRED"),
            ("[auth-login] done failure_kind=other", "LOGIN_FAILED"),
            ("[auth-login] step=callback_received", "LOGIN_INCOMPLETE"),
            ("[auth-login] step=code_exchanged", "LOGIN_INCOMPLETE"),
            ("TLS handshake timeout", "NETWORK_ERROR"),
            ("RESOURCE_EXHAUSTED", "RATE_LIMITED"),
        ]
        for log, expected in pairs:
            with self.subTest(log=log):
                self.assertEqual(doctor.classify(log, "2.40.0")["status"], expected)

    def test_only_recent_log_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "test.log"
            self.assertEqual(doctor.read_tail(file), "")
            file.write_bytes(b"secret" + b"_" * doctor.LIMIT + b"\xff")
            self.assertNotIn("secret", doctor.read_tail(file))


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.local = Path(tmp.name)
        self.cache = self.local / "antigravity-updater/installer.exe"
        self.cache.parent.mkdir()
        self.cache.write_bytes(b"synthetic bytes only")
        self.folder = self.local / "AntigravityDoctor/backups/2.40.0"
        self.meta = {"version": "2.40.0", "state": "google", "product": True, "installer": True}
        inspection = patch.object(doctor, "inspect_files", return_value={"installer": self.meta})
        inspection.start()
        self.addCleanup(inspection.stop)
        launch = patch.object(doctor.subprocess, "Popen")
        self.launch = launch.start()
        self.addCleanup(launch.stop)

    def test_backup_repeat_and_explicit_restore(self):
        doctor.manage_installer(example(), self.local, False)
        self.cache.unlink()
        doctor.manage_installer(example(), self.local, False)
        self.launch.assert_not_called()
        doctor.manage_installer(example(), self.local, True)
        self.launch.assert_called_once_with([str(self.folder / "installer.exe")], cwd=self.folder)

    def test_refuse_tampering_and_never_overwrite(self):
        doctor.manage_installer(example(), self.local, False)
        file = self.folder / "installer.exe"
        file.write_bytes(b"changed")
        for restore in (True, False):
            with self.assertRaises(doctor.CheckError):
                doctor.manage_installer(example(), self.local, restore)
        self.assertEqual(file.read_bytes(), b"changed")
        self.launch.assert_not_called()

    def test_block_wrong_version_signer_or_product_at_backup_and_restore(self):
        doctor.manage_installer(example(), self.local, False)
        for key, value in [("version", "2.39.0"), ("state", "unknown"), ("state", "other"),
                           ("state", "invalid"), ("product", False), ("installer", False)]:
            with self.subTest(key=key, value=value), patch.dict(self.meta, {key: value}):
                with self.assertRaises(doctor.CheckError):
                    doctor.check_installer(self.cache, "2.40.0")
                with self.assertRaises(doctor.CheckError):
                    doctor.manage_installer(example(), self.local, True)
        self.launch.assert_not_called()

    def test_do_not_launch_with_missing_backup_or_running_app(self):
        with self.assertRaises(doctor.CheckError):
            doctor.manage_installer(example(), self.local, True)
        doctor.manage_installer(example(), self.local, False)
        with self.assertRaises(doctor.CheckError):
            doctor.manage_installer(dict(example(), running=True), self.local, True)
        self.launch.assert_not_called()

    def test_unverified_desktop(self):
        info = example()
        info["app"]["state"] = "invalid"
        with self.assertRaises(doctor.CheckError):
            doctor.manage_installer(info, self.local, False)
        self.assertFalse(self.folder.exists())
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
