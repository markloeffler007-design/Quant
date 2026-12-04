"""BTC and ETH five-minute market data for the strategy experiments."""

import math
from datetime import UTC, date, datetime, time
from pathlib import Path

import numpy as np
import psycopg

from import_prices import archive_rows, archive_segments, candle_return_pct, candle_timestamp, merge_candles
from search_latest import closed_klines, current_binance_slot

SYMBOLS = ("BTCUSDT", "ETHUSDT")
MARKET_SCHEMA = """
CREATE TABLE IF NOT EXISTS market_bars (
    symbol text NOT NULL, open_time timestamptz NOT NULL,
    opening double precision NOT NULL, high double precision NOT NULL,
    low double precision NOT NULL, closing double precision NOT NULL,
    volume double precision NOT NULL, quote_volume double precision NOT NULL,
    taker_buy_quote double precision NOT NULL,
    PRIMARY KEY (symbol, open_time)
)
"""


def prices(row):
    values = tuple(float(row[i]) for i in (1, 2, 3, 4, 5, 7, 10))
    opening, high, low, closing, volume, quote, buy = values
    if not all(map(math.isfinite, values)) or not (0 < low <= min(opening, closing) <= max(opening, closing) <= high):
        raise ValueError("Ungültige OHLC-Kurse")
    if volume < 0 or not 0 <= buy <= quote:
        raise ValueError("Ungültiges Handelsvolumen")
    return values


def import_market(url, start: date, end: date, symbols=SYMBOLS, directory: Path | None = None):
    today = datetime.now(UTC).date()
    if not start < end <= today or any(symbol not in SYMBOLS for symbol in symbols):
        raise ValueError("Ungültiger Importzeitraum oder unbekanntes Handelspaar.")
    with psycopg.connect(url, autocommit=True) as db:
        db.execute(MARKET_SCHEMA)
        for symbol in symbols:
            for archive, begin, until in archive_segments(start, end, today, directory, symbol):
                first = int(datetime.combine(begin, time.min, UTC).timestamp())
                last = int(datetime.combine(until, time.min, UTC).timestamp())
                bars = {}
                invalid = 0
                for name, line, row in archive_rows(archive):
                    try:
                        ts = candle_timestamp(row[0], first, last)
                        if ts is None:
                            continue
                        bar = prices(row)
                        if ts in bars and bars[ts] != bar:
                            bars[ts] = None
                            raise ValueError("Widersprüchliche Kerzen")
                        bars[ts] = bar
                    except (ValueError, IndexError) as error:
                        if not invalid:
                            print(f"{name}, Zeile {line}: {error}")
                        invalid += 1
                valid = [(ts, bar) for ts, bar in bars.items() if bar is not None]
                if not valid:
                    print(f"{symbol} {begin} bis {until}: keine verwertbaren Kerzen.")
                    continue
                with db.transaction(), db.cursor() as cur:
                    cur.execute("CREATE TEMP TABLE staged_market (LIKE market_bars) ON COMMIT DROP")
                    with cur.copy("COPY staged_market FROM STDIN") as copy:
                        for ts, bar in valid:
                            copy.write_row((symbol, datetime.fromtimestamp(ts, UTC), *bar))
                    cur.execute("""
                        INSERT INTO market_bars SELECT * FROM staged_market ORDER BY symbol, open_time
                        ON CONFLICT (symbol, open_time) DO UPDATE SET
                        (opening, high, low, closing, volume, quote_volume, taker_buy_quote) =
                        (excluded.opening, excluded.high, excluded.low, excluded.closing,
                         excluded.volume, excluded.quote_volume, excluded.taker_buy_quote)
                        WHERE market_bars IS DISTINCT FROM excluded
                    """)
                    if symbol == "BTCUSDT":
                        cur.execute("""CREATE TEMP TABLE staged_candles ON COMMIT DROP AS
                            SELECT open_time, ((closing / opening - 1) * 100)::real AS return_pct
                            FROM staged_market""")
                        merge_candles(cur)
                print(f"{symbol} {begin} bis {until}: {len(valid)} Kerzen gespeichert, {invalid} auffällige Zeilen.")


# Columns in the analysis grid: BTC return, open, high, low, close, quote volume,
# taker buy quote volume, ETH return. Missing cells stay NaN, including missing bars.
def load_grid(url):
    with psycopg.connect(url) as db:
        db.execute(MARKET_SCHEMA)
        db.commit()
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        limits = db.execute("""SELECT extract(epoch from min(open_time))::bigint / 300,
            extract(epoch from max(open_time))::bigint / 300 FROM btc_candles
            WHERE open_time <= now() - interval '5 minutes'""").fetchone()
        first, last = limits
        if first is None:
            return 0, np.empty((0, 8))
        data = np.full((last - first + 1, 8), np.nan)
        with db.cursor(name="market_history") as cur:
            cur.execute("""SELECT extract(epoch from b.open_time)::bigint / 300, b.return_pct,
                p.opening, p.high, p.low, p.closing, p.quote_volume, p.taker_buy_quote,
                (e.closing/e.opening-1)*100 FROM btc_candles b
                LEFT JOIN market_bars p ON p.symbol='BTCUSDT' AND p.open_time=b.open_time
                LEFT JOIN market_bars e ON e.symbol='ETHUSDT' AND e.open_time=b.open_time
                WHERE b.open_time <= now() - interval '5 minutes' ORDER BY b.open_time""")
            while batch := cur.fetchmany(8192):
                block = np.asarray(batch, dtype=float)
                data[block[:, 0].astype(int) - first] = block[:, 1:]
        return first, data


def live_grid(length, context_columns):
    end = current_binance_slot()
    # Previous completed clock hour may start up to 23 bars before the decision.
    count = max(length, 12 + end % 12 if context_columns else 0,
                13 if context_columns == 6 else 0)
    start = end - count
    data = np.full((count, 8), np.nan)
    for symbol in SYMBOLS if context_columns >= 3 else SYMBOLS[:1]:
        first = end - 6 if symbol == "ETHUSDT" else start
        for i, row in enumerate(closed_klines(symbol, first, end), start=first-start):
            try:
                opening, high, low, closing, _, quote, buy = prices(row)
                ret = candle_return_pct(opening, closing)
            except (TypeError, IndexError, ValueError) as error:
                raise ValueError(f"{symbol}: Ungültige Marktdaten an Position {i + 1}.") from error
            if symbol == "BTCUSDT":
                data[i, :7] = ret, opening, high, low, closing, quote, buy
            else:
                data[i, 7] = ret
    return start, data
