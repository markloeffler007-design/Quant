import json
import unittest
from datetime import UTC, datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from search_latest import CANDLE_MS, PATTERN_LENGTH, latest_from_binance


class LatestCandleTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2025, 1, 1, tzinfo=UTC)
        self.start_ms = int(self.start.timestamp()) * 1000
        self.end_ms = self.start_ms + PATTERN_LENGTH * CANDLE_MS
        self.rows = []
        for index in range(PATTERN_LENGTH):
            opening = self.start_ms + index * CANDLE_MS
            closing_price = "99" if index % 2 else "101"
            self.rows.append([opening, "100", "101", "99", closing_price, "1", opening + CANDLE_MS - 1])

    def test_requests_only_closed_candles_and_preserves_return_order(self):
        with patch("search_latest.read_file", side_effect=[
            json.dumps({"serverTime": self.end_ms + 12345}), json.dumps(self.rows)
        ]) as read_file:
            start, returns = latest_from_binance()
        self.assertEqual(start, self.start)
        self.assertEqual(len(returns), PATTERN_LENGTH)
        for i, value in enumerate(returns):
            self.assertAlmostEqual(value, -1 if i % 2 else 1)
        query = parse_qs(urlsplit(read_file.call_args.args[0]).query)
        self.assertEqual(query, {
            "symbol": ["BTCUSDT"], "interval": ["5m"], "limit": ["40"],
            "startTime": [str(self.start_ms)], "endTime": [str(self.end_ms - 1)],
        })

    def test_rejects_missing_candle_replaced_by_forming_candle(self):
        forming = [self.end_ms, "100", "101", "99", "101", "1", self.end_ms + CANDLE_MS - 1]
        rows = self.rows[:-1] + [forming]
        with patch("search_latest.read_file", side_effect=[
            json.dumps({"serverTime": self.end_ms}), json.dumps(rows)
        ]):
            with self.assertRaisesRegex(ValueError, "5-Minuten-Fenster"):
                latest_from_binance()
