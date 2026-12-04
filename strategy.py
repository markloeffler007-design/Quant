"""Causal analogue search and supervised four-block distance weights."""

from bisect import bisect_left
from dataclasses import dataclass

import numpy as np

from search_sequences import FOLLOWUP_LENGTH

H = FOLLOWUP_LENGTH
# Number of context columns included in each successive experiment.
CONTEXT = {"equal": 0, "blocks": 0, "hour": 2, "eth": 3, "market": 6, "nn": 2}


def trailing_sum(values, width):
    """Output at i uses only rows [i-width, i)."""
    finite = np.isfinite(values)
    sums = np.r_[0., np.cumsum(np.where(finite, values, 0.))]
    counts = np.r_[0, np.cumsum(finite)]
    out = np.full(len(values) + 1, np.nan)
    if len(values) >= width:
        out[width:] = np.where(counts[width:] - counts[:-width] == width,
                               sums[width:] - sums[:-width], np.nan)
    return out


class History:
    def __init__(self, first_slot, data):
        self.first = first_slot
        self.data = data
        self.r = data[:, 0]
        self.valid = np.isfinite(self.r) & (self.r > -100)
        self.clean = np.where(self.valid, self.r, 0.)
        self.bad = np.r_[0, np.cumsum(~self.valid)]
        self.squares = np.r_[0., np.cumsum(self.clean**2)]
        with np.errstate(divide="ignore", invalid="ignore"):
            log_btc = np.log1p(self.r / 100)
            log_eth = np.log1p(data[:, 7] / 100)
            # Last *completed UTC clock hour*, at each five-minute decision.
            i = np.arange(len(data) + 1)
            hour = i - (first_slot + i) % 12
            trend = np.expm1(trailing_sum(log_btc, 12)) * 100
            vol = np.sqrt(trailing_sum(self.r**2, 12).clip(min=0))
            divergence = (np.expm1(trailing_sum(log_btc, 6)) - np.expm1(trailing_sum(log_eth, 6))) * 100
            span = (data[:, 2] - data[:, 3]) / data[:, 1] * 100
            quote = data[:, 5]
            volume_ratio = quote / (trailing_sum(quote, 12)[:-1] / 12)
            flow = 2 * data[:, 6] / quote - 1
            self.context = np.column_stack((
                np.where(hour >= 0, trend[hour.clip(min=0)], np.nan),
                np.where(hour >= 0, vol[hour.clip(min=0)], np.nan),
                divergence, np.r_[np.nan, span], np.r_[np.nan, np.log(volume_ratio)], np.r_[np.nan, flow],
            ))
        self.context[~np.isfinite(self.context)] = np.nan
        # Fixed units, independent of future data, on the return-percentage scale.
        self.context *= [0.1, 0.2, 0.2, 0.25, 0.1, 0.1]
        self.outcome = np.full(len(data) + 1, np.nan)
        self.exact = np.zeros(len(data) + 1, dtype=bool)
        if len(data) >= H:
            entry, exit_close = data[:len(data)-H+1, 1], data[H-1:, 4]
            exact = np.isfinite(entry) & np.isfinite(exit_close)
            self.exact[:len(entry)] = exact
            proxy = np.expm1(trailing_sum(log_btc, H)[H:]) * 100
            self.outcome[:len(entry)] = np.where(np.isfinite(proxy),
                                                 np.where(exact, (exit_close / entry - 1) * 100, proxy), np.nan)

    def query(self, i, length, model):
        if i < length or i > len(self.r) or self.bad[i] != self.bad[i-length]:
            raise ValueError("Die Eingabekerzen enthalten eine Lücke oder die Historie ist zu kurz.")
        context = self.context[i, :CONTEXT[model]]
        if not np.all(np.isfinite(context)):
            raise ValueError(f"Kontext für '{model}' fehlt. Marktdaten für den Zeitraum ergänzen.")
        return self.r[i-length:i], context


@dataclass
class Neighbours:
    starts: np.ndarray
    blocks: np.ndarray
    context_cost: np.ndarray
    net: np.ndarray

    def summary(self, weights):
        squared = self.blocks @ weights + self.context_cost
        # Keep the kernel bandwidth independent of the learned weights.
        band = max(float(np.median(self.blocks.mean(axis=1) + self.context_cost)), 1e-8)
        kernel = np.exp(-(squared - squared.min()) / band)
        prob = kernel / kernel.sum()
        order = np.argsort(self.net)
        q10 = self.net[order[np.searchsorted(np.cumsum(prob[order]), 0.1)]]
        return dict(mean=float(prob @ self.net), win=float(prob @ (self.net > 0)),
                    q10=float(q10), radius=float(np.sqrt(squared.max())), count=len(prob)), prob, band


def neighbours(history, query, context, slot, weights, cost, k=50, history_days=0):
    length = len(query)
    first = max(0, slot - history.first - history_days * 288) if history_days else 0
    # Context can reach back into the previous clock hour for short patterns.
    span = max(length, 23) if len(context) else length
    stop = min(len(history.r), slot - history.first - span) - length - H + 1
    n = stop - first
    if n <= 0:
        return None
    block = length // len(weights)
    scores = np.zeros(n)
    for b, weight in enumerate(weights):
        offset = first + b * block
        q = query[b*block:(b+1)*block]
        if block == 1:
            scores += weight * (history.clean[offset:offset+n] - q[0])**2
            continue
        # Distances to every rolling block, without materialising a million 40-vectors.
        dot = np.correlate(history.clean[offset:offset+n+block-1], q, "valid")
        ss = history.squares[offset+block:offset+block+n] - history.squares[offset:offset+n]
        scores += weight * np.maximum(ss + q @ q - 2*dot, 0.) / block
    centres = slice(first + length, stop + length)
    for j, value in enumerate(context):
        scores += (history.context[centres, j] - value)**2
    valid = history.bad[first+length+H:stop+length+H] == history.bad[first:stop]
    valid &= np.isfinite(history.outcome[centres])
    scores[~valid | ~np.isfinite(scores)] = np.inf
    available = int(np.isfinite(scores).sum())
    if not available:
        return None
    # Greedy exact nearest-first selection. Grow the shortlist until it contains
    # k disjoint windows; include all ties at the partition boundary.
    size = min(available, k * 4)
    while True:
        threshold = np.partition(scores, size-1)[size-1]
        candidates = np.flatnonzero(scores <= threshold)
        ordered = candidates[np.argsort(scores[candidates], kind="stable")]
        by_time, selected = [], []
        for candidate in ordered:
            pos = bisect_left(by_time, candidate)
            if pos and candidate - by_time[pos-1] < span + H:
                continue
            if pos < len(by_time) and by_time[pos] - candidate < span + H:
                continue
            by_time.insert(pos, candidate)
            selected.append(first + candidate)
            if len(selected) == k:
                break
        if len(selected) == k or size == available:
            break
        size = min(available, size*2)
    starts = np.array(selected)
    deltas = history.r[starts[:, None] + np.arange(length)] - query
    blocks = (deltas.reshape(-1, len(weights), block)**2).mean(axis=2)
    extra = ((history.context[starts+length, :len(context)] - context)**2).sum(axis=1)
    return Neighbours(starts, blocks, extra, history.outcome[starts+length] - cost)


def softmax(logits):
    exp = np.exp(logits - np.max(logits))
    return exp / exp.sum()


class Metric:
    """Four global block weights or one weight per candle from a 2→4→length network."""
    def __init__(self, kind, length=40):
        self.kind = kind
        dimensions = length if kind == "nn" else 4
        self.bias = np.zeros(dimensions)
        self.w1 = np.random.default_rng(42).normal(0, 0.25, (2, 4))
        self.w2 = np.zeros((4, dimensions))

    def weights(self, context):
        if self.kind == "nn":
            hidden = np.tanh(context[:2] @ self.w1)
            return softmax(hidden @ self.w2 + self.bias)
        return softmax(self.bias)

    def train(self, examples):
        if self.kind == "equal" or not examples:
            return
        # Supervised Huber error on the realised query return; neighbours' outcomes
        # are fully observed before each query. Ridge shrinks sparse fits to uniform.
        for _ in range(60):
            gb = np.zeros_like(self.bias)
            g1, g2 = np.zeros_like(self.w1), np.zeros_like(self.w2)
            for context, group, target in examples:
                w = self.weights(context)
                stats, p, bandwidth = group.summary(w)
                residual = np.clip(stats["mean"] - target, -1., 1.)
                grad = -residual * ((p * (group.net - stats["mean"])) @ group.blocks) / bandwidth
                dz = w * (grad - w @ grad)
                gb += dz
                if self.kind == "nn":
                    hidden = np.tanh(context[:2] @ self.w1)
                    g2 += np.outer(hidden, dz)
                    g1 += np.outer(context[:2], (1-hidden**2) * (self.w2 @ dz))
            self.bias -= 2 * (gb / len(examples) + 0.002*self.bias)
            if self.kind == "nn":
                self.w1 -= 2 * (g1 / len(examples) + 0.002*self.w1)
                self.w2 -= 2 * (g2 / len(examples) + 0.002*self.w2)
