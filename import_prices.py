"""Import BTC/USDT 5-minute candles and their sliding 40+20 candle windows."""

import argparse
import csv
import hashlib
import io
import math
import re
import sys
import zipfile
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from time import sleep
from urllib.error import HTTPError
from urllib.request import urlopen

import psycopg

from settings import get_database_url


ARCHIVE_ROOT = "https://data.binance.vision/data/spot"
CANDLES_PER_DAY = 24 * 60 // 5

# Take 59 candles of context on each side so consecutive imports also create
# windows that cross the boundary of the newly imported range.
UPSERT_SEQUENCES = """
WITH windows AS (
    SELECT open_time AS sequence_start,
           lead(open_time, 59) OVER ordered AS sequence_end,
           array_agg(return_pct) OVER pattern AS embedding,
           array_agg(return_pct) OVER followup AS next_returns
    FROM btc_candles
    WHERE open_time BETWEEN %(first)s - interval '295 minutes'
                        AND %(last)s + interval '295 minutes'
    WINDOW ordered AS (ORDER BY open_time),
           pattern AS (ordered ROWS BETWEEN CURRENT ROW AND 39 FOLLOWING),
           followup AS (ordered ROWS BETWEEN 40 FOLLOWING AND 59 FOLLOWING)
)
INSERT INTO btc_sequences (sequence_start, embedding, next_returns)
SELECT sequence_start, embedding::vector(40), next_returns::vector(20)
FROM windows
WHERE sequence_start <= %(last)s
  AND sequence_end = sequence_start + interval '295 minutes'
ON CONFLICT (sequence_start) DO UPDATE
SET embedding = EXCLUDED.embedding, next_returns = EXCLUDED.next_returns
WHERE (btc_sequences.embedding, btc_sequences.next_returns)
      IS DISTINCT FROM (EXCLUDED.embedding, EXCLUDED.next_returns)
"""


def read_file(url: str, archive_dir: Path | None) -> bytes:
    if archive_dir is not None:
        return (archive_dir / url.rsplit("/", 1)[-1]).read_bytes()

    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as response:
                return response.read()
        except HTTPError as error:
            if error.code == 404:
                raise FileNotFoundError(url) from error
            if attempt == 2 or error.code not in (429, 500, 502, 503, 504):
                raise
            retry_after = error.headers.get("Retry-After", "")
            sleep(int(retry_after) if retry_after.isdecimal() else 2**attempt)
    raise AssertionError("Unreachable download retry state")


def read_archive(period: str, name: str, archive_dir: Path | None, symbol: str = "BTCUSDT") -> bytes:
    url = f"{ARCHIVE_ROOT}/{period}/klines/{symbol}/5m/{symbol}-5m-{name}.zip"
    checksum = read_file(f"{url}.CHECKSUM", archive_dir).split(maxsplit=1)
    if not checksum or not re.fullmatch(rb"[0-9a-fA-F]{64}", checksum[0]):
        raise ValueError(f"Ungültige SHA-256-Prüfsumme für {url}")
    archive = read_file(url, archive_dir)
    if hashlib.sha256(archive).hexdigest().encode() != checksum[0].lower():
        raise ValueError(f"SHA-256-Prüfung fehlgeschlagen für {url}")
    return archive


def candle_return_pct(opening: float, closing: float) -> float:
    if not all(math.isfinite(price) and price > 0 for price in (opening, closing)):
        raise ValueError("Ungültiger Eröffnungs- oder Schlusskurs")
    return_pct = (closing / opening - 1) * 100
    if not math.isfinite(return_pct) or return_pct <= -100:
        raise ValueError("Ungültige Rendite")
    return return_pct


def archive_rows(archive: bytes):
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        files = [name for name in zipped.namelist() if name.endswith(".csv")]
        if len(files) != 1:
            raise ValueError("Das Archiv muss genau eine Kerzen-CSV enthalten.")
        with zipped.open(files[0]) as csv_file:
            rows = csv.reader(io.TextIOWrapper(csv_file, encoding="utf-8-sig", newline=""))
            for line, row in enumerate(rows, start=1):
                yield files[0], line, row


def candle_timestamp(raw: str, start_ts: int, end_ts: int) -> int | None:
    raw_ts = int(raw)
    unit = 1_000_000 if raw_ts >= 100_000_000_000_000 else 1_000
    ts, remainder = divmod(raw_ts, unit)
    if not start_ts <= ts < end_ts:
        return None
    if remainder or ts % 300:
        raise ValueError(f"Zeitstempel {raw_ts} liegt außerhalb des 5-Minuten-Rasters")
    return ts


def read_candles(archive: bytes, start: date, end: date) -> Iterator[tuple[datetime, float]]:
    start_ts = int(datetime.combine(start, time.min, UTC).timestamp())
    end_ts = int(datetime.combine(end, time.min, UTC).timestamp())
    # Buffer one archive so late rows and duplicates can be resolved before COPY.
    # None marks a timestamp for which the source contains conflicting returns.
    returns: dict[int, float | None] = {}
    issue_count = 0
    first_issue = ""
    for filename, line, row in archive_rows(archive):
        try:
            ts = candle_timestamp(row[0], start_ts, end_ts)
            if ts is None:
                continue
            return_pct = candle_return_pct(float(row[1]), float(row[4]))
            if ts in returns and returns[ts] != return_pct:
                returns[ts] = None
                raise ValueError(f"Widersprüchliche Renditen für Zeitstempel {row[0]}")
            returns[ts] = return_pct
        except (IndexError, ValueError) as error:
            if issue_count == 0:
                first_issue = f"Zeile {line}: {error}"
            issue_count += 1

    if issue_count:
        print(
            f"{filename}: {issue_count} auffällige Zeile(n). Erste Meldung: {first_issue}.",
            file=sys.stderr,
        )
    for ts, return_pct in sorted(returns.items()):
        if return_pct is not None:
            yield datetime.fromtimestamp(ts, UTC), return_pct


def archive_segments(
    start: date, end: date, today: date, archive_dir: Path | None, symbol: str = "BTCUSDT"
) -> Iterator[tuple[bytes, date, date]]:
    current = start
    while current < end:
        next_month = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
        segment_end = min(end, next_month)
        archive = None
        if next_month <= today:
            try:
                archive = read_archive("monthly", current.strftime("%Y-%m"), archive_dir, symbol)
            except FileNotFoundError:
                # The monthly bundle may not yet be published.
                pass
        if archive is not None:
            yield archive, current, segment_end
            current = segment_end
            continue

        while current < segment_end:
            next_day = current + timedelta(days=1)
            daily = read_archive("daily", current.isoformat(), archive_dir, symbol)
            yield daily, current, next_day
            current = next_day


def historical_candles(
    start: date, end: date, today: date, archive_dir: Path | None
) -> Iterator[tuple[datetime, float]]:
    for archive, begin, until in archive_segments(start, end, today, archive_dir):
        yield from read_candles(archive, begin, until)


def import_candles(
    database_url: str, candles: Iterator[tuple[datetime, float]]
) -> tuple[int, int]:
    with psycopg.connect(database_url) as connection, connection.cursor() as cursor:
        cursor.execute("CREATE TEMP TABLE staged_candles (LIKE btc_candles) ON COMMIT DROP")
        with cursor.copy("COPY staged_candles (open_time, return_pct) FROM STDIN") as copy:
            for candle in candles:
                copy.write_row(candle)

        return merge_candles(cursor)


def merge_candles(cursor) -> tuple[int, int]:
    cursor.execute("SELECT min(open_time), max(open_time), count(*) FROM staged_candles")
    first, last, count = cursor.fetchone()
    if not count:
        raise ValueError("Der gewählte Zeitraum enthält keine Kerzen.")

    cursor.execute("LOCK TABLE btc_candles IN SHARE ROW EXCLUSIVE MODE")
    cursor.execute("""
        INSERT INTO btc_candles (open_time, return_pct)
        SELECT open_time, return_pct FROM staged_candles
        ON CONFLICT (open_time) DO UPDATE SET return_pct = EXCLUDED.return_pct
        WHERE btc_candles.return_pct IS DISTINCT FROM EXCLUDED.return_pct
    """)
    cursor.execute(UPSERT_SEQUENCES, {"first": first, "last": last})
    return count, cursor.rowcount


def main() -> int:
    today = datetime.now(UTC).date()
    parser = argparse.ArgumentParser(description="Historische BTC/USDT-Kerzen importieren.")
    parser.add_argument("--start", type=date.fromisoformat, help="Startdatum (UTC, inklusive)")
    parser.add_argument("--end", type=date.fromisoformat, help="Enddatum (UTC, exklusiv)")
    parser.add_argument("--archive-dir", type=Path, help="Ordner mit lokalen ZIPs und Prüfsummen")
    args = parser.parse_args()
    end = args.end or today - timedelta(days=1)
    start = args.start or end - timedelta(days=3 * 365)
    if not start < end <= today:
        parser.error("--start muss vor --end liegen und --end darf höchstens heute (UTC) sein.")

    try:
        count, changed = import_candles(
            get_database_url(),
            historical_candles(start, end, today, args.archive_dir),
        )
    except (OSError, ValueError, zipfile.BadZipFile, psycopg.Error) as error:
        print(f"Import fehlgeschlagen: {error}", file=sys.stderr)
        return 1

    print(f"{count:,} Kerzen gelesen. {changed:,} Sequenzen angelegt oder aktualisiert.")
    expected = (end - start).days * CANDLES_PER_DAY
    if count < expected:
        print(
            f"Für {expected - count:,} der {expected:,} Zeitfenster fehlt eine verwertbare Kerze.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
