import csv
import io
import unittest
import zipfile
from contextlib import redirect_stderr
from datetime import UTC, date, datetime

from import_prices import read_candles


class HistoricalArchiveTests(unittest.TestCase):
    def test_isolated_bad_rows_do_not_discard_valid_candles(self):
        start = datetime(2018, 2, 1, tzinfo=UTC)
        first_ms = int(start.timestamp()) * 1000
        interval = 300_000
        rows = [
            [first_ms + 2 * interval, 100, 100, 100, 100],
            [first_ms, 100, 102, 100, 102],
            [first_ms, 100, 102, 100, 102],
            [first_ms + interval, 0, 100, 0, 100],
            [first_ms + interval + 1, 100, 100, 100, 100],
            [first_ms + 3 * interval, 100, 101, 100, 101],
            [first_ms + 3 * interval, 100, 105, 100, 105],
            [first_ms + 3 * interval, 100, 101, 100, 101],
            [],
            [first_ms + 4 * interval, 100, 100, 100, 100],
        ]
        csv_text = io.StringIO()
        csv.writer(csv_text).writerows(rows)
        archive = io.BytesIO()
        name = "BTCUSDT-5m-2018-02.csv"
        with zipfile.ZipFile(archive, "w") as zipped:
            zipped.writestr(name, csv_text.getvalue())

        with redirect_stderr(io.StringIO()) as warnings:
            candles = list(read_candles(archive.getvalue(), start.date(), date(2018, 3, 1)))

        self.assertEqual([(ts - start).total_seconds() for ts, _ in candles], [0, 600, 1200])
        self.assertAlmostEqual(candles[0][1], 2.0)
        self.assertEqual([value for _, value in candles[1:]], [0.0, 0.0])
        self.assertIn(name, warnings.getvalue())
        self.assertIn("Zeile 4", warnings.getvalue())
        self.assertIn("Ungültiger Eröffnungs- oder Schlusskurs", warnings.getvalue())
