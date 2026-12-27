"""Controlled locks on disposable Windows fixture executables only."""

import contextlib
import io
import os
import shutil
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fixtures import lab


class Cleanup(unittest.TestCase):
    @contextlib.contextmanager
    def transient_lock(self, name):
        errors = []
        log = io.StringIO()
        unlink = os.unlink
        handle = None

        def hold(path):
            nonlocal handle
            handle = handles.enter_context(path.open("rb"))

        def release_after_two_failures(path, *args, **kwargs):
            try:
                return unlink(path, *args, **kwargs)
            except PermissionError as exc:
                if handle and Path(path) == Path(handle.name):
                    errors.append(exc.winerror)
                    if len(errors) == 2:
                        handle.close()
                raise

        with (
            contextlib.ExitStack() as handles,
            contextlib.redirect_stderr(log),
            patch.object(os, "unlink", release_after_two_failures),
        ):
            yield hold
        self.assertEqual(errors, [32, 32])
        self.assertIn(name, log.getvalue())
        self.assertIn("WinError 32", log.getvalue())
        self.assertNotIn(str(Path(handle.name).parent), log.getvalue())

    def test_transient_orca_lock_reports_first_error_and_removes_tree(self):
        with self.transient_lock("orca.exe") as hold:
            with lab() as host:
                folder = host.path.parent
                hold(host.cli)
        self.assertFalse(folder.exists())

    def test_relocated_executable_lock_at_class_cleanup(self):
        from test_relocation import Rediscovery

        class LockedRelocation(Rediscovery):
            def test_hold(self):
                hold(self.moved)

        with self.transient_lock("codex.exe") as hold:
            result = unittest.TestResult()
            unittest.TestSuite([LockedRelocation("test_hold")]).run(result)
            self.assertTrue(result.wasSuccessful(), result.errors)
            self.assertEqual(result.testsRun, 1)
        self.assertFalse(LockedRelocation.dir.exists())

    def test_busy_image_then_unrelated_error_keeps_both_codes(self):
        log = io.StringIO()
        first = OSError(0, "busy", "orca.exe", 5)
        other = OSError(0, "invalid directory", "orca.exe", 267)
        unlink = os.unlink

        def fail_image(path):
            if Path(path) == host.cli:
                raise next(errors)
            return unlink(path)

        errors = iter([first, other])
        with contextlib.ExitStack() as cleanup:
            with (
                self.assertRaises(OSError) as caught,
                contextlib.redirect_stderr(log),
                patch.object(os, "unlink", fail_image),
                lab() as host,
            ):
                cleanup.callback(shutil.rmtree, host.path.parent)
            self.assertIs(caught.exception, other)
            self.assertIs(other.__context__, first)
            self.assertIn("WinError 5", log.getvalue())

    def test_persistent_lock_fails_with_first_error_and_other_files_do_not_retry(self):
        unlink = os.unlink
        for image in (True, False):
            errors = []

            def record(path):
                try:
                    unlink(path)
                except PermissionError as exc:
                    errors.append(exc)
                    raise

            with self.subTest(image=image), contextlib.ExitStack() as cleanup:
                with (
                    self.assertRaises(PermissionError) as caught,
                    contextlib.redirect_stderr(io.StringIO()),
                    patch.object(os, "unlink", record),
                    lab() as host,
                ):
                    cleanup.callback(shutil.rmtree, host.path.parent)
                    target = host.cli if image else host.path / "binding.json"
                    cleanup.enter_context(target.open("rb"))
                    start = time.monotonic()
                self.assertLess(time.monotonic() - start, 1.5)
                self.assertIs(caught.exception, errors[0])
                self.assertEqual(caught.exception.winerror, 32)
                self.assertEqual(len(errors), 6 if image else 1)
                self.assertTrue(target.exists())
