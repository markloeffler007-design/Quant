"""Use the latest 40 completed BTC/USDT candles as the input for a historical search."""

import argparse
import json
import os
import sys
import webbrowser
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import psycopg

from settings import get_database_url

from import_prices import candle_return_pct, read_file
from search_sequences import FOLLOWUP_LENGTH, PATTERN_LENGTH, search_and_plot


API_ROOT = "https://data-api.binance.vision/api/v3"
CANDLE_MS = 300_000
CANDLE_DURATION = timedelta(milliseconds=CANDLE_MS)


def current_binance_slot() -> int:
    clock = json.loads(read_file(f"{API_ROOT}/time", archive_dir=None))
    if not isinstance(clock, dict) or type(clock.get("serverTime")) is not int:
        raise ValueError("Binance hat keine gültige Serverzeit geliefert.")
    return clock["serverTime"] // CANDLE_MS


def closed_klines(symbol: str, start: int, end: int) -> list:
    params = urlencode({
        "symbol": symbol, "interval": "5m", "limit": end - start,
        "startTime": start * CANDLE_MS, "endTime": end * CANDLE_MS - 1,
    })
    rows = json.loads(read_file(f"{API_ROOT}/klines?{params}", archive_dir=None))
    if not isinstance(rows, list) or len(rows) != end - start:
        raise ValueError(f"{symbol}: Binance hat für das aktuelle Zeitfenster unvollständige Daten geliefert.")
    for index, row in enumerate(rows):
        open_ms = (start + index) * CANDLE_MS
        if not isinstance(row, list) or len(row) < 7:
            raise ValueError(f"Unvollständige Binance-Kerze an Position {index + 1}.")
        if row[0] != open_ms or row[6] != open_ms + CANDLE_MS - 1:
            raise ValueError("Die Binance-Kerzen bilden kein lückenloses, abgeschlossenes 5-Minuten-Fenster.")
    return rows


def latest_from_binance() -> tuple[datetime, list[float]]:
    end = current_binance_slot()
    start = end - PATTERN_LENGTH
    returns = []
    for index, row in enumerate(closed_klines("BTCUSDT", start, end)):
        try:
            returns.append(candle_return_pct(float(row[1]), float(row[4])))
        except (ValueError, TypeError) as error:
            raise ValueError(f"Ungültige Kurse in Binance-Kerze {index + 1}.") from error
    return datetime.fromtimestamp(start * (CANDLE_MS // 1000), UTC), returns


def latest_from_db(database_url: str) -> tuple[datetime, list[float]]:
    with psycopg.connect(database_url) as connection:
        rows = connection.execute(
            """
            SELECT open_time, return_pct FROM btc_candles
            WHERE open_time <= CURRENT_TIMESTAMP - interval '5 minutes'
            ORDER BY open_time DESC LIMIT %s
            """,
            (PATTERN_LENGTH,),
        ).fetchall()
    if len(rows) < PATTERN_LENGTH:
        raise ValueError(f"Die Datenbank enthält weniger als {PATTERN_LENGTH} abgeschlossene Kerzen.")
    rows.reverse()
    start = rows[0][0].astimezone(UTC)
    if rows[-1][0].astimezone(UTC) - start != (PATTERN_LENGTH - 1) * CANDLE_DURATION:
        raise ValueError("Die jüngsten gespeicherten Kerzen enthalten eine Zeitlücke.")
    return start, [return_pct for _, return_pct in rows]


def main() -> int:
    parser = argparse.ArgumentParser(description="Mit den neuesten abgeschlossenen BTC/USDT-Kerzen suchen.")
    parser.add_argument(
        "--source", choices=["binance", "db"], default="binance",
        help="Quelle der Eingabekerzen (Standard: binance)",
    )
    parser.add_argument("--output", type=Path, help="Dateiname des Diagramms (Standard ohne --open: matches.png)")
    parser.add_argument("--open", action="store_true", help="Diagramm öffnen, ohne --output als neue temporäre PNG")
    args = parser.parse_args()
    database_url = get_database_url()

    try:
        if args.source == "db":
            start, returns = latest_from_db(database_url)
        else:
            start, returns = latest_from_binance()
        end = start + PATTERN_LENGTH * CANDLE_DURATION
        print(f"Eingabe ({args.source}): {start:%Y-%m-%d %H:%M} bis {end:%Y-%m-%d %H:%M} UTC (Ende exklusiv)")
        print("Kerzenrenditen (%): " + ", ".join(f"{value:+.4f}" for value in returns))
        # All 60 candles of a historical match must be complete before the input begins.
        latest_match_start = start - (PATTERN_LENGTH + FOLLOWUP_LENGTH) * CANDLE_DURATION
        output = args.output
        if output is None and not args.open:
            output = Path("matches.png")
        saved = search_and_plot(database_url, returns, output, latest_match_start)
    except (OSError, ValueError, psycopg.Error) as error:
        print(f"Suche fehlgeschlagen: {error}", file=sys.stderr)
        return 1
    if args.open:
        try:
            if sys.platform == "win32":
                os.startfile(saved.resolve())
            elif not webbrowser.open(saved.resolve().as_uri()):
                raise OSError("Kein Bildbetrachter verfügbar")
        except (OSError, webbrowser.Error) as error:
            print(f"Bitte öffne das gespeicherte Diagramm manuell ({saved.absolute()}): {error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
