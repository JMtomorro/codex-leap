"""Only temporary homes and an in-memory systemd stand-in, even on a desktop."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import leap


class Manager:
    def __init__(self, path):
        self.path = path
        self.active = self.enabled = self.legacy = False
        self.failure = None
        self.changes = []

    def __call__(self, cmd, *args):
        if cmd == "show":
            if args[0] == leap.LEGACY:
                if self.legacy:
                    return "LoadState=loaded\nActiveState=active\nUnitFileState=enabled"
                return "LoadState=not-found\nActiveState=inactive"
            if not self.path.exists():
                return "LoadState=not-found\nActiveState=inactive"
            return (
                f"LoadState=loaded\nFragmentPath={self.path}\n"
                f"ActiveState={'active' if self.active else 'inactive'}\n"
                f"UnitFileState={'enabled' if self.enabled else 'disabled'}"
            )
        self.changes.append(cmd)
        if self.failure == cmd:
            self.failure = None
            raise subprocess.CalledProcessError(1, cmd)
        if cmd == "daemon-reload":
            return ""
        if args[-1] != leap.UNIT:
            raise AssertionError("Unexpected unit")
        if cmd == "enable":
            self.enabled = True
        elif cmd == "disable":
            self.enabled = False
            if "--now" in args:
                self.active = False
        elif cmd == "stop":
            self.active = False
        elif cmd == "restart":
            self.active = True
        elif cmd == "is-active":
            if not self.active:
                raise subprocess.CalledProcessError(3, cmd)
        else:
            raise AssertionError(cmd)
        return ""


class TestInstall(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory(prefix="leap test "))
        self.home = Path(home)
        config = self.home / "custom config"
        self.enterContext(
            patch.dict(os.environ, HOME=home, XDG_CONFIG_HOME=str(config))
        )
        self.app = leap.Install()
        self.assertEqual(self.app.unit, config / "systemd/user" / leap.UNIT)
        self.manager = Manager(self.app.unit)
        self.enterContext(patch.object(leap, "ctl", side_effect=self.manager))
        self.enterContext(patch.object(leap, "check_desktop"))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))

    def test_round_trip_and_idempotence(self):
        self.app.install()
        self.assertTrue(self.manager.enabled and self.manager.active)
        for name, path in self.app.files.items():
            self.assertEqual(path.read_bytes(), leap.payload()[name])
            self.assertEqual(path.stat().st_mode & 0o077, 0)
        before = self.manager.changes.copy()
        self.app.install()
        self.assertEqual(self.manager.changes, before)
        self.app.uninstall()
        self.app.uninstall()
        self.assertFalse(self.app.unit.exists() or self.app.root.exists())
        self.assertFalse(self.manager.active or self.manager.enabled)

    def test_existing_reader_not_touched(self):
        self.manager.legacy = True
        with self.assertRaisesRegex(leap.Refuse, "Existing"):
            self.app.install()
        self.assertEqual(self.manager.changes, [])
        self.assertFalse(self.app.root.exists())

    def test_local_edits_preserved(self):
        self.app.install()
        self.app.files["reader.py"].write_text("my local change")
        before = self.manager.changes.copy()
        for fn in self.app.install, self.app.uninstall:
            with self.assertRaisesRegex(leap.Refuse, "edited"):
                fn()
        self.assertEqual(self.manager.changes, before)
        self.assertEqual(self.app.files["reader.py"].read_text(), "my local change")

    def test_unrelated_files_preserved(self):
        self.app.install()
        local = self.app.root / "notes.txt"
        local.write_text("keep")
        self.app.uninstall()
        self.assertEqual(local.read_text(), "keep")
        self.assertFalse(self.app.record.exists())

    def test_unmanaged_unit_rejected(self):
        self.app.unit.parent.mkdir(parents=True)
        self.app.unit.write_text("foreign")
        with self.assertRaisesRegex(leap.Refuse, "Unmanaged"):
            self.app.install()
        self.assertEqual(self.app.unit.read_text(), "foreign")
        self.assertEqual(self.manager.changes, [])

    def test_symlink_rejected(self):
        self.app.root.parent.mkdir(parents=True)
        self.app.root.symlink_to(self.home)
        with self.assertRaisesRegex(leap.Refuse, "symlink"):
            self.app.install()
        self.assertEqual(self.manager.changes, [])

    def test_failure_after_start_leaves_no_new_unit(self):
        self.manager.failure = "is-active"
        with self.assertRaises(subprocess.CalledProcessError):
            self.app.install()
        self.assertFalse(self.app.unit.exists() or self.app.root.exists())
        self.assertFalse(self.manager.active or self.manager.enabled)

    def test_failed_update_restores_old_version_and_service(self):
        self.app.install()
        new = {**leap.payload(), "reader.py": b"# newer"}
        self.manager.failure = "restart"
        with (
            patch.object(leap, "payload", return_value=new),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            self.app.install()
        self.assertEqual(self.app.inspect(leap.unit_info(leap.UNIT)), leap.payload())
        self.assertTrue(self.manager.active and self.manager.enabled)

    def test_run_blocks_second_instance(self):
        self.manager.legacy = True
        with (
            patch.object(os, "geteuid", return_value=1000),
            patch.object(sys, "argv", ["leap", "run"]),
            patch.object(os, "execv") as launch,
            self.assertRaisesRegex(leap.Refuse, "second reader"),
        ):
            leap.main()
        launch.assert_not_called()

    def test_probe_does_not_apply_or_write(self):
        with (
            patch.object(os, "geteuid", return_value=1000),
            patch.object(sys, "argv", ["leap", "probe"]),
            patch.object(os, "execv") as launch,
        ):
            leap.main()
        self.assertEqual(launch.call_args.args[1][-1], "--probe")
        self.assertEqual(self.manager.changes, [])
        self.assertFalse(self.app.unit.exists() or self.app.root.exists())

    def test_root_refused(self):
        with (
            patch.object(os, "geteuid", return_value=0),
            patch.object(sys, "argv", ["leap", "install"]),
            self.assertRaisesRegex(leap.Refuse, "sudo"),
        ):
            leap.main()
        self.assertEqual(self.manager.changes, [])
