"""Exercise the local launcher without downloading packages or opening ports."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import start


class LauncherTests(unittest.TestCase):
    def test_install_cache_and_failed_refresh(self):
        with tempfile.TemporaryDirectory() as directory, patch("start.subprocess.run") as run:
            root = Path(directory)
            stamp, source = root / "stamp", root / "manifest"
            source.write_text("first")
            start.install_if_changed(stamp, [source], ["install"])
            start.install_if_changed(stamp, [source], ["install"])
            run.assert_called_once_with(["install"], check=True)
            source.write_text("second")
            run.side_effect = subprocess.CalledProcessError(1, "install")
            with self.assertRaises(subprocess.CalledProcessError):
                start.install_if_changed(stamp, [source], ["install"])
            run.side_effect = None
            start.install_if_changed(stamp, [source], ["install"])
            self.assertEqual(run.call_count, 3)

    def test_start_preserves_existing_configuration(self):
        with tempfile.TemporaryDirectory() as directory, patch("start.install_if_changed"):
            root = Path(directory)
            env = root / ".env"
            (root / ".env.example").write_text("GROQ_API_KEY=")
            with patch.object(start, "ROOT", root), patch("start.subprocess.run"):
                start.install()
                self.assertEqual(env.stat().st_mode & 0o777, 0o600)
                env.write_text("custom settings")
                start.install(refresh=True)
                self.assertEqual(env.read_text(), "custom settings")

    def test_server_exit_stops_sibling(self):
        api, ui = Mock(), Mock()
        api.poll.return_value = None
        ui.poll.return_value = 1
        with patch("start.subprocess.Popen", side_effect=[api, ui]):
            self.assertEqual(start.serve(), 1)
        api.terminate.assert_called_once()
        ui.terminate.assert_not_called()
        api.wait.assert_called_once()
        ui.wait.assert_called_once()

    def test_start_failure_reaps_backend(self):
        api = Mock()
        api.poll.return_value = None
        with patch("start.subprocess.Popen", side_effect=[api, OSError("missing frontend")]):
            with self.assertRaises(OSError):
                start.serve()
        api.terminate.assert_called_once()
        api.wait.assert_called_once()
