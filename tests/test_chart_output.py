import errno
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import search_latest
from search_sequences import search_and_plot


class ChartOutputTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 2, 20, 45, tzinfo=UTC)
        self.returns = [0.1, -0.1] * 20
        self.matches = [(self.start, 0.0, self.returns, [0.0] * 20)]

    def test_refused_replacement_preserves_old_file_and_reports_matches(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "matches.png"
            target.write_bytes(b"previous image")
            failure = OSError(errno.EINVAL, "Invalid argument", str(target))
            with (
                patch("search_sequences.find_matches", return_value=self.matches),
                patch.object(Path, "replace", side_effect=failure),
                redirect_stdout(io.StringIO()) as stdout,
                self.assertRaisesRegex(OSError, "Diagramm konnte nicht gespeichert werden"),
            ):
                search_and_plot("test", self.returns, target)
            self.assertIn(self.start.isoformat(), stdout.getvalue())
            self.assertEqual(target.read_bytes(), b"previous image")
            self.assertEqual(list(Path(folder).iterdir()), [target])

    def test_open_uses_a_fresh_png_for_each_windows_viewer(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("tempfile.tempdir", folder),
            patch.object(sys, "argv", ["search_latest.py", "--open"]),
            patch.object(search_latest, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr)),
            patch.object(search_latest.os, "startfile", create=True) as open_file,
            patch.object(search_latest, "latest_from_binance", return_value=(self.start, self.returns)),
            patch("search_sequences.find_matches", return_value=self.matches),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(search_latest.main(), 0)
            self.assertEqual(search_latest.main(), 0)
            paths = [call.args[0] for call in open_file.call_args_list]
            self.assertEqual(len(set(paths)), 2)
            for path in paths:
                self.assertEqual(path.parent, Path(folder).resolve())
                with Image.open(path) as image:
                    self.assertEqual(image.format, "PNG")
                    image.verify()
