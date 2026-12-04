"""Chronological model fitting, calibration and walk-forward trading simulation."""

from dataclasses import dataclass

import numpy as np

from strategy import CONTEXT, H, Metric, neighbours


@dataclass(frozen=True)
class Rules:
    fee_bps: float = 10
    spread_bps: float = 2
    slippage_bps: float = 2
    min_edge_pct: float = 0.05
    min_neighbours: int = 20
    history_days: int = 0
    train_queries: int = 48
    calibration_queries: int = 24
    step_bars: int = 289

    def __post_init__(self):
        if not all(np.isfinite(v) and v >= 0 for v in (self.fee_bps, self.spread_bps, self.slippage_bps, self.min_edge_pct)):
            raise ValueError("Kosten und Puffer müssen endlich und nichtnegativ sein.")
        if not 1 <= self.min_neighbours <= 50 or self.history_days < 0:
            raise ValueError("Ungültige Nachbarzahl oder Historiendauer.")
        if self.train_queries < 12 or self.calibration_queries < 8 or self.step_bars < 1:
            raise ValueError("Mindestens 12 Trainingsfälle, 8 Kalibrierungsfälle und eine positive Schrittweite wählen.")

    @property
    def cost(self):
        # Fees/slippage per side, one full bid-ask spread per round trip.
        return (2*self.fee_bps + self.spread_bps + 2*self.slippage_bps) / 100


@dataclass
class Fit:
    metric: Metric
    radius: float = 0
    edge: float = np.inf
    training: int = 0
    calibration: int = 0

    def buy(self, signal, rules):
        return (signal["count"] >= rules.min_neighbours and signal["radius"] <= self.radius
                and signal["mean"] > self.edge)


def forecast(history, source, i, length, fit, rules):
    query, context = source.query(i, length, fit.metric.kind)
    weights = fit.metric.weights(context)
    group = neighbours(history, query, context, source.first+i, weights, rules.cost,
                       history_days=rules.history_days)
    if group is None:
        return None
    stats, _, _ = group.summary(weights)
    return group, stats, context


def period(last, count, step):
    return range(last - (count-1)*step, last+1, step)


def fit_before(history, query_slot, length, kind, rules):
    # Purge the largest input context (40 bars) and the entire 20-bar label.
    last = min(len(history.r)-H, query_slot-history.first-40-H)
    calibration = period(last, rules.calibration_queries, rules.step_bars)
    training = period(calibration.start-40-H, rules.train_queries, rules.step_bars)
    fit = Fit(Metric(kind, length))

    def cases(indices):
        for i in indices:
            if i < 40 or not np.isfinite(history.outcome[i]):
                continue
            if history.bad[i] != history.bad[i-length] or not np.isfinite(history.context[i, :CONTEXT[kind]]).all():
                continue
            pred = forecast(history, history, i, length, fit, rules)
            if pred and pred[1]["count"] >= rules.min_neighbours:
                yield i, pred, history.outcome[i]-rules.cost

    if kind != "equal":
        examples = [(ctx, group, target) for _, (group, _, ctx), target in cases(training)]
        fit.training = len(examples)
        if len(examples) < 12:
            return fit
        fit.metric.train(examples)
    samples = [(i, stats, target) for i, (_, stats, _), target in cases(calibration)]
    fit.calibration = len(samples)
    if len(samples) >= 8:
        fit.radius = float(np.quantile([s["radius"] for _, s, _ in samples], 0.9))
        # Flat is an explicit alternative. Require at least three eligible examples.
        best = 0.
        for edge in (rules.min_edge_pct, rules.min_edge_pct+0.05, rules.min_edge_pct+0.15):
            realised = []
            flat_at = -1
            for i, stats, target in samples:
                if i >= flat_at and stats["radius"] <= fit.radius and stats["mean"] > edge:
                    realised.append(target)
                    flat_at = i + H
            if len(realised) >= 3:
                growth = float(np.prod(np.maximum(0., 1 + np.array(realised)/100)) - 1)
                if growth > best:
                    best, fit.edge = growth, edge
    return fit


def equity_stats(history, decisions, rules):
    equity = peak = 1.
    drawdown = 0.
    trades = []
    approx = 0
    for i, buy in decisions:
        if not buy or equity <= 0:
            continue
        path = (np.cumprod(1+history.r[i:i+H]/100)-1)*100
        if history.exact[i]:
            prices = history.data[i:i+H, 4]
            path = np.where(np.isfinite(prices), (prices/history.data[i, 1]-1)*100, path)
        else:
            approx += 1
        path -= rules.cost/2
        path[-1] = history.outcome[i] - rules.cost
        marks = equity * np.maximum(0., 1 + path/100)
        peaks = np.maximum.accumulate(np.r_[peak, marks])[1:]
        drawdown = max(drawdown, float(np.max(1 - marks/peaks)))
        equity, peak = float(marks[-1]), float(peaks[-1])
        trades.append(path[-1])
    return dict(trades=len(trades), net_pct=(equity-1)*100, max_drawdown_pct=drawdown*100,
                hit_pct=100*np.mean(np.array(trades)>0) if trades else None, proxy_trades=approx)


def walk_forward(history, rules, length, folds, test_queries, kinds):
    if folds < 2 or test_queries < 1:
        raise ValueError("Mindestens zwei Testabschnitte mit je einem Testzeitpunkt wählen.")
    schedule = list(period(len(history.r)-H, folds*test_queries, rules.step_bars))
    if schedule[0] < 40 + H + (rules.train_queries + rules.calibration_queries)*rules.step_bars:
        raise ValueError("Zu wenig Historie für die konfigurierten Trainings- und Testabschnitte.")
    profiles = [(n, "equal") for n in (12, 24, 40)] + [(length, k) for k in kinds if k != "equal"]
    profiles.append((length, "momentum"))
    reports, ledger = [], []
    next_entry = {}
    for fold in range(folds):
        times = schedule[fold*test_queries:(fold+1)*test_queries]
        for n, kind in profiles:
            fit = None if kind == "momentum" else fit_before(history, history.first+times[0], n, kind, rules)
            decisions = []
            flat_at = next_entry.get((n, kind), -1)
            unknown_trades = 0
            for i in times:
                # The signal is formed before looking up its test outcome below.
                if history.bad[i] != history.bad[i-n]:
                    continue
                mean = radius = None
                if kind == "momentum":
                    buy = bool(np.prod(1+history.r[i-n:i]/100) > 1)
                else:
                    if not np.isfinite(history.context[i, :CONTEXT[kind]]).all():
                        continue
                    pred = forecast(history, history, i, n, fit, rules)
                    if pred is None:
                        continue
                    _, stats, _ = pred
                    mean, radius = stats["mean"], stats["radius"]
                    buy = fit.buy(stats, rules)
                buy = buy and i >= flat_at
                if buy:
                    flat_at = i + H
                known = np.isfinite(history.outcome[i])
                if known:
                    decisions.append((i, buy))
                elif buy:
                    unknown_trades += 1
                ledger.append(dict(fold=fold+1, model=kind, length=n, slot=history.first+i,
                                   long=int(buy), expected_net_pct=mean, distance=radius,
                                   realised_net_if_long_pct=history.outcome[i]-rules.cost if known else None))
            next_entry[n, kind] = flat_at
            performance = equity_stats(history, decisions, rules)
            if unknown_trades or not decisions:
                performance.update(net_pct=None, max_drawdown_pct=None, hit_pct=None)
            reports.append(dict(fold=fold+1, model=kind, length=n, first_slot=history.first+times[0],
                                last_slot=history.first+times[-1], scheduled=len(times), evaluated=len(decisions),
                                train=fit.training if fit else 0, calibration=fit.calibration if fit else 0,
                                unknown_trades=unknown_trades, **performance))
            print(f"Abschnitt {fold+1}/{folds}, {kind}/{n}: {len(decisions)} auswertbare Zeitpunkte.", flush=True)
    return reports, ledger
