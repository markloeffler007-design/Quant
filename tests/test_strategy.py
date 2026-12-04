import csv
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from experiment import Fit, Rules, equity_stats, fit_before, forecast
from strategy import History, Metric, neighbours
from workflow import backtest_report


def market(n=8000):
    rng = np.random.default_rng(42)
    r = rng.normal(0.01, 0.18, n)
    close = 100 * np.cumprod(1+r/100)
    opening = close / (1+r/100)
    vol = rng.uniform(100, 500, n)
    return np.column_stack((r, opening, np.maximum(opening, close)*1.001,
                            np.minimum(opening, close)*0.999, close, vol,
                            vol*rng.uniform(0.25, 0.75, n), r+rng.normal(0, 0.05, n)))


class StrategyTests(unittest.TestCase):
    def test_exact_weighted_distances_cutoff_gaps_and_overlap(self):
        data = market(420)
        data[52] = np.nan
        hist = History(5, data)
        q, ctx = hist.query(320, 24, "eth")
        weights = np.array([0.1, 0.2, 0.3, 0.4])
        group = neighbours(hist, q, ctx, hist.first+320, weights, 0.1)
        candidates = []
        for s in range(420):
            if s+44 > 320-24:
                break
            if not np.isfinite(hist.r[s:s+44]).all():
                continue
            distance = np.mean(((hist.r[s:s+24]-q)**2).reshape(4, 6), axis=1) @ weights
            distance += np.sum((hist.context[s+24, :3]-ctx)**2)
            if np.isfinite(distance):
                candidates.append((distance, s))
        expected = []
        for d, s in sorted(candidates):
            if all(abs(s-other) >= 44 for other in expected):
                expected.append(s)
        np.testing.assert_array_equal(group.starts, expected)
        np.testing.assert_allclose(group.net, (data[group.starts+43, 4]/data[group.starts+24, 1]-1)*100-0.1)
        self.assertTrue(np.all(group.starts+44 <= 296))

    def test_fit_and_forecast_do_not_depend_on_query_outcome_or_later_bars(self):
        data = market()
        slot = 6000
        rules = Rules(train_queries=12, calibration_queries=8, step_bars=31, min_neighbours=5)
        estimates = []
        for sample in (data, np.vstack((data[:slot], market(len(data)-slot)))):
            hist = History(0, sample)
            fit = fit_before(hist, slot, 40, "nn", rules)
            pred = forecast(hist, hist, slot, 40, fit, rules)
            self.assertEqual(len(fit.metric.weights(hist.context[slot, :2])), 40)
            self.assertEqual(fit.training, 12)
            self.assertEqual(fit.calibration, 8)
            estimates.append((fit.metric.bias.copy(), fit.metric.w2.copy(), fit.radius, fit.edge, pred[1]["mean"]))
        for before, after in zip(*estimates):
            np.testing.assert_allclose(before, after)
        self.assertGreater(np.linalg.norm(estimates[0][1]), 0)

    def test_context_uses_last_complete_clock_hour_and_synchronised_eth(self):
        data = market(100)
        hist = History(2, data)
        i = 55
        hour_end = i - ((hist.first+i) % 12)
        hour_r = data[hour_end-12:hour_end, 0]
        self.assertAlmostEqual(hist.context[i, 0], (np.prod(1+hour_r/100)-1)*10)
        divergence = (np.prod(1+data[i-6:i, 0]/100) - np.prod(1+data[i-6:i, 7]/100))*100
        self.assertAlmostEqual(hist.context[i, 2], divergence*0.2)
        data[i-1, 7] = np.nan
        with self.assertRaisesRegex(ValueError, "Kontext"):
            History(2, data).query(i, 40, "eth")

    def test_legacy_outcome_and_costs_and_uncalibrated_signal(self):
        data = market(120)
        data[:, 1:] = np.nan
        hist = History(0, data)
        rules = Rules()
        self.assertAlmostEqual(rules.cost, 0.26)
        actual = np.prod(1+data[80:100, 0]/100)*100-100-rules.cost
        stats = equity_stats(hist, [(80, True)], rules)
        self.assertAlmostEqual(stats["net_pct"], actual)
        self.assertEqual(stats["proxy_trades"], 1)
        self.assertFalse(Fit(Metric("blocks")).buy(dict(count=50, radius=0, mean=5), rules))

    def test_backtest_report_carries_open_positions_across_fold_boundaries(self):
        data = market(700)
        data[:, 0] = 0.1
        data[:, 1:] = np.nan  # Legacy BTC returns only.
        rules = Rules(train_queries=12, calibration_queries=8, min_neighbours=2, step_bars=1)
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            folder = Path(tmp)
            report = backtest_report(History(0, data), rules, 40,
                                     dict(models=[], folds=2, test_queries=15), folder)
            self.assertIn("Walk-forward-Backtest", report)
            with (folder / "entscheidungen.csv").open(encoding="utf-8-sig") as file:
                trades = [r for r in csv.DictReader(file) if r["model"] == "momentum" and r["long"] == "1"]
            self.assertEqual(len(trades), 2)
            self.assertEqual(datetime.fromisoformat(trades[1]["decision_utc"])
                             - datetime.fromisoformat(trades[0]["decision_utc"]), timedelta(minutes=100))
