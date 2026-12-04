"""Find and plot the 50 closest historical sequences for 40 candle returns."""

import argparse
import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import psycopg
from matplotlib.cm import ScalarMappable
from matplotlib.colors import LinearSegmentedColormap, Normalize
from matplotlib.figure import Figure

from settings import get_database_url


PATTERN_LENGTH = 40
FOLLOWUP_LENGTH = 20
# pgvector accumulates squared differences in single precision.
MAX_QUERY_NORM = math.sqrt(3.4028234663852886e38) / 2


def cumulative_returns(returns: list[float]) -> list[float]:
    cumulative = [0.0]
    value = 1.0
    for return_pct in returns:
        value *= 1 + return_pct / 100
        cumulative.append((value - 1) * 100)
    return cumulative


def parse_returns(raw: str) -> list[float]:
    try:
        values = [float(part) for part in raw.split(",")]
    except ValueError as error:
        raise argparse.ArgumentTypeError("Kommagetrennte Zahlen mit Dezimalpunkt erwartet.") from error
    if len(values) != PATTERN_LENGTH:
        raise argparse.ArgumentTypeError(f"Genau {PATTERN_LENGTH} Renditen erwartet, erhalten: {len(values)}.")
    if not all(math.isfinite(value) and value > -100 for value in values):
        raise argparse.ArgumentTypeError("Renditen müssen endlich und größer als -100 sein.")
    if math.hypot(*values) > MAX_QUERY_NORM or not math.isfinite(cumulative_returns(values)[-1]):
        raise argparse.ArgumentTypeError("Die Renditen überschreiten den darstellbaren Wertebereich.")
    return values


def find_matches(
    database_url: str, returns: list[float], latest_match_start: datetime | None = None,
) -> list[tuple[datetime, float, list[float], list[float]]]:
    with psycopg.connect(database_url) as connection:
        return connection.execute(
            """
            SELECT sequence_start, embedding <-> %s::vector(40) AS distance,
                   embedding::real[], next_returns::real[]
            FROM btc_sequences
            WHERE sequence_start <= COALESCE(%s::timestamptz, 'infinity'::timestamptz)
            ORDER BY distance, sequence_start
            LIMIT 50
            """,
            (json.dumps(returns), latest_match_start),
        ).fetchall()


def draw_matches(
    query: list[float],
    matches: list[tuple[datetime, float, list[float], list[float]]],
    output: Path | None,
    distance_label: str = "Euklidische Distanz zur Eingabe",
) -> Path:
    figure = Figure(figsize=(12, 6), layout="constrained")
    chart = figure.subplots()
    color_map = LinearSegmentedColormap.from_list("distance", ["#06733e", "#e2a53e", "#68091e"])
    distances = Normalize(vmin=matches[0][1], vmax=matches[-1][1])
    pattern_length = len(query)
    total_length = pattern_length + FOLLOWUP_LENGTH

    chart.axvspan(pattern_length, total_length, color="#eef2f5", zorder=0, label="20 Folgekerzen")
    for _, distance, pattern, followup in reversed(matches):
        chart.plot(
            range(total_length + 1), cumulative_returns(pattern + followup),
            color=color_map(distances(distance)), linewidth=1.1, alpha=0.85,
        )
    chart.plot(
        range(pattern_length + 1), cumulative_returns(query),
        color="#14233c", linestyle="--", linewidth=2, label="Eingabe",
    )
    chart.axvline(pattern_length, color="#687585", linewidth=1)
    chart.set(
        title=f"BTC/USDT · {len(matches)} historische Treffer",
        xlabel="Anzahl Kerzen seit Sequenzbeginn (je 5 Minuten)",
        ylabel="Kumulierte Rendite (%)",
        xlim=(0, total_length),
    )
    chart.grid(axis="y", alpha=0.2)
    chart.legend(loc="upper left")

    if distances.vmin != distances.vmax:
        colorbar = figure.colorbar(ScalarMappable(norm=distances, cmap=color_map), ax=chart, pad=0.02)
        colorbar.set_label(distance_label)
    if output is not None and output.suffix.lower() != ".png":
        figure.savefig(output, dpi=160)
        return output

    # Finish encoding the PNG before replacing an existing file. For a new
    # viewer window, keep the unique file in the system's temporary directory.
    png = NamedTemporaryFile(prefix="quant-", suffix=".png", delete=False,
                             dir=output.parent if output is not None else None)
    path = Path(png.name)
    try:
        with png:
            figure.savefig(png, format="png", dpi=160)
        return path if output is None else path.replace(output)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def search_and_plot(
    database_url: str, returns: list[float], output: Path | None, latest_match_start: datetime | None = None,
) -> Path:
    matches = find_matches(database_url, returns, latest_match_start)
    if not matches:
        raise ValueError("Keine passenden historischen Sequenzen vorhanden. Mehr Historie mit import_prices.py importieren.")
    print("Rang  Sequenzbeginn (UTC)          Distanz")
    for rank, (sequence_start, distance, _, _) in enumerate(matches, start=1):
        print(f"{rank:>4}  {sequence_start.astimezone(UTC).isoformat()}  {distance:10.6f}")
    if output is not None and not output.suffix:
        output = output.with_suffix(".png")
    try:
        saved = draw_matches(returns, matches, output)
    except OSError as error:
        target = output.absolute() if output is not None else "temporärer Ordner"
        raise OSError(f"Diagramm konnte nicht gespeichert werden ({target}): {error}") from error
    print(f"Diagramm gespeichert in {saved.absolute()}")
    return saved


def main() -> int:
    parser = argparse.ArgumentParser(description="Ähnliche BTC/USDT-Sequenzen finden und zeichnen.")
    parser.add_argument("--returns", type=parse_returns, required=True, help="40 kommagetrennte Renditen in Prozent")
    parser.add_argument("--output", type=Path, default=Path("matches.png"), help="Dateiname des Diagramms")
    args = parser.parse_args()
    try:
        search_and_plot(get_database_url(), args.returns, args.output)
    except (OSError, ValueError, psycopg.Error) as error:
        print(f"Suche fehlgeschlagen: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
