"""VS Code workflow for market data, historical research and the live search."""

import csv
import html
import os
import subprocess
import sys
import tomllib
import webbrowser
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import psycopg

from experiment import Rules, fit_before, forecast, walk_forward
from market_data import SYMBOLS, import_market, live_grid, load_grid
from search_sequences import draw_matches
from settings import get_database_url
from strategy import CONTEXT, H, History


ROOT = Path(__file__).resolve().parent


def start_compose():
    cmd = ["docker", "compose", "up", "-d", "--wait"]
    if sys.platform in ("win32", "darwin"):
        check = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                               capture_output=True, timeout=30)
        if check.returncode:
            print("Docker Desktop wird gestartet …", flush=True)
            subprocess.run(["docker", "desktop", "start"], check=True, timeout=180)
    subprocess.run(cmd, check=True, cwd=ROOT)


def utc(slot):
    return datetime.fromtimestamp(int(slot)*300, UTC)


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def table(headers, rows):
    cells = "".join(f"<th>{html.escape(label)}</th>" for label in headers)
    lines = []
    for row in rows:
        cells_html = "".join(f"<td>{html.escape(str(item))}</td>" for item in row)
        lines.append(f"<tr>{cells_html}</tr>")
    return f"<table><thead><tr>{cells}</tr></thead><tbody>{''.join(lines)}</tbody></table>"


def page(title, content):
    return f"""<!doctype html><html lang="de"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
    <style>body{{font:16px/1.5 Inter,system-ui,sans-serif;color:#142d30;background:#f7faf8;margin:auto;
    padding:3vw;max-width:1050px}}h1,h2{{line-height:1.2}}img{{max-width:100%;height:auto}}
    table{{border-collapse:collapse;display:block;overflow:auto}}td,th{{text-align:right;padding:.35rem .7rem;
    border-bottom:1px solid #cdd8d2;white-space:nowrap}}th{{background:#e5eee8}}a{{color:#12654b}}
    </style><main><h1>{title}</h1>{content}</main></html>"""


def pct(number):
    return "n. v." if number is None else f"{number:.3f} %"


def search(history, source, length, kind, rules, folder):
    i = len(source.r)
    slot = source.first + i
    source.query(i, length, kind)
    print(f"Kalibriere {kind} anhand früherer Zeitpunkte …", flush=True)
    fit = fit_before(history, slot, length, kind, rules)
    pred = forecast(history, source, i, length, fit, rules)
    if pred is None:
        raise ValueError(f"Keine verwertbaren historischen Treffer für '{kind}'. Historie oder Marktdaten ergänzen.")
    group, stats, context = pred
    query, _ = source.query(i, length, kind)
    weights = fit.metric.weights(context)
    distances = np.sqrt(group.blocks @ weights + group.context_cost)
    chart_rows, rows = [], []
    for j in np.argsort(distances, kind="stable"):
        s = group.starts[j]
        stamp = utc(history.first+s)
        chart_rows.append((stamp, distances[j], history.r[s:s+length].tolist(),
                           history.r[s+length:s+length+H].tolist()))
        rows.append((len(rows)+1, stamp.strftime("%Y-%m-%d %H:%M"), f"{distances[j]:.5f}", pct(group.net[j])))
    chart = folder / "bitcoin.png"
    draw_matches(query.tolist(), chart_rows, chart, "Gewichtete Distanz zur Eingabe")
    signal = "Long" if fit.buy(stats, rules) else "Abwarten"
    edge = pct(fit.edge) if np.isfinite(fit.edge) else "keine freigegebene Einstiegsschwelle"
    reasons = []
    if not np.isfinite(fit.edge):
        reasons.append("Die Kalibrierung hat keine Einstiegsschwelle freigegeben.")
    if stats["count"] < rules.min_neighbours:
        reasons.append("Zu wenige zeitlich getrennte Treffer.")
    if fit.calibration >= 8 and stats["radius"] > fit.radius:
        reasons.append("Die Treffer liegen weiter entfernt als bei 90 % der Kalibrierungsfälle.")
    if np.isfinite(fit.edge) and stats["mean"] <= fit.edge:
        reasons.append("Die mittlere Nettorendite erreicht den Puffer nicht.")
    approx = int(np.sum(~history.exact[group.starts+length]))
    source_label = "Lokale BTC-Historie" if source is history else "Binance Spot"
    weight_label = "Kerzengewichte" if kind == "nn" else "Blockgewichte"
    content = f"""<p>{source_label} · BTC/USDT · {utc(slot-length):%Y-%m-%d %H:%M} bis {utc(slot):%Y-%m-%d %H:%M} UTC
    · Modell {kind} · {length} Eingabe- und {H} Folgekerzen</p><h2>Modellsignal: {signal}</h2>
    <p>{' '.join(reasons)}</p>
    <p>Gewichtetes Mittel netto <b>{pct(stats['mean'])}</b> · Positive Verläufe
    <b>{pct(stats['win']*100)}</b> · Unteres 10-%-Quantil <b>{pct(stats['q10'])}</b></p>
    <p>{stats['count']} disjunkte Treffer · Angenommene Handelskosten {pct(rules.cost)} pro Rundlauf.
    Bei {approx} Treffern basiert die Nettorendite auf verketteten Kerzenrenditen.</p>
    <p>Datenbankhistorie: {utc(history.first):%Y-%m-%d %H:%M} bis
    {utc(history.first+len(history.r)-1):%Y-%m-%d %H:%M} UTC (Kerzenbeginn).</p>
    <img src="bitcoin.png" alt="Vergleichsverläufe mit den folgenden 20 Kerzen">
    <details><summary>{length} Eingaberenditen anzeigen</summary>
    <p>{', '.join(f'{r:+.4f} %' for r in query)}</p></details>
    <p>{weight_label} (alt nach neu): {', '.join(f'{v:.1%}' for v in weights)}.
    Trainingsfälle: {fit.training}. Kalibrierungsfälle: {fit.calibration}.
    Einstiegspuffer: {edge}. Treffer-Radius: {stats['radius']:.4f}, kalibrierte Grenze: {fit.radius:.4f}.</p>
    <h2>Historische Treffer</h2>"""
    content += table(["Rang", "Beginn (UTC)", "Distanz", "Netto nach 100 Minuten"], rows)
    print(f"{signal} · {stats['count']} Treffer · erwartete Nettorendite {pct(stats['mean'])}")
    return page("Bitcoin-Sequenzsuche", content)


def backtest_report(history, rules, length, config, folder):
    kinds = config["models"]
    if len(set(kinds)) != len(kinds) or any(k not in CONTEXT for k in kinds):
        raise ValueError("Unbekanntes oder doppeltes Vergleichsmodell.")
    results, ledger = walk_forward(history, rules, length, config["folds"], config["test_queries"], kinds)
    for row in results:
        row["start_utc"] = utc(row.pop("first_slot")).isoformat()
        row["end_utc"] = utc(row.pop("last_slot")).isoformat()
    for row in ledger:
        row["decision_utc"] = utc(row.pop("slot")).isoformat()
    write_csv(folder / "abschnitte.csv", results)
    write_csv(folder / "entscheidungen.csv", ledger)
    rows = [(r["fold"], r["start_utc"][:10], r["model"], r["length"], f"{r['evaluated']}/{r['scheduled']}",
             r["trades"], pct(r["net_pct"]), pct(r["max_drawdown_pct"]), pct(r["hit_pct"]), r["proxy_trades"], r["unknown_trades"]) for r in results]
    content = f"""<p>Lokale Historie · BTC/USDT · Long oder Cash · Haltedauer 100 Minuten · Kosten {pct(rules.cost)}.
    Jeder Abschnitt beginnt mit neuem Vergleichskapital. Drawdown auf Basis der 5-Minuten-Schlusskurse.</p>
    <p><a href="abschnitte.csv">Abschnitte als CSV</a></p>"""
    if ledger:
        content += '<p><a href="entscheidungen.csv">Einzelentscheidungen als CSV</a></p>'
    content += table(["Abschnitt", "Beginn UTC", "Modell", "Kerzen", "Auswertbar", "Trades",
                      "Rendite netto", "Max. Drawdown", "Gewinnquote", "Trades mit Renditenäherung", "Offener Datenfehler im Trade"], rows)
    return page("Walk-forward-Backtest", content)


def run(config):
    options = config["run"]
    mode = options["mode"]
    kind = options["model"]
    length = options["length"]
    if mode not in ("suche", "backtest", "daten") or kind not in CONTEXT or length not in (12, 24, 40):
        raise ValueError("Ungültiger Modus, Modellname oder Fensterlänge in strategie.toml.")
    if options["source"] not in ("binance", "db"):
        raise ValueError("source muss binance oder db sein.")
    rules = Rules(**config["rules"])
    if options["start_docker"]:
        start_compose()
    url = get_database_url()
    settings = config["data"]
    today = datetime.now(UTC).date()
    end = date.fromisoformat(settings["end"]) if settings["end"] else today-timedelta(days=1)
    directory = ROOT / settings["archive_dir"] if settings["archive_dir"] else None
    if mode == "daten":
        import_market(url, date.fromisoformat(settings["start"]), end, SYMBOLS, directory)
        return
    first, grid = load_grid(url)
    if not len(grid):
        print(f"Leere BTC-Datenbank. Lade {settings['bootstrap_days']} Tage Marktdaten …", flush=True)
        begin = max(date.fromisoformat(settings["start"]), end-timedelta(days=settings["bootstrap_days"]))
        import_market(url, begin, end, SYMBOLS, directory)
        first, grid = load_grid(url)
        if not len(grid):
            raise ValueError("Keine verwertbaren BTC-Kerzen im Importzeitraum.")
    models = config["backtest"]["models"] if mode == "backtest" else [kind]
    if settings["auto_enrich"] and any(model in ("eth", "market") for model in models):
        missing = [symbol for symbol, col in zip(SYMBOLS, (1, 7)) if not np.isfinite(grid[:, col]).any()]
        if missing:
            begin = max(date.fromisoformat(settings["start"]), utc(first).date())
            until = min(end, utc(first + len(grid) - 1).date() + timedelta(days=1))
            print(f"Ergänze {', '.join(missing)} für den Modellvergleich ({begin} bis {until}, UTC) …", flush=True)
            import_market(url, begin, until, missing, directory)
            first, grid = load_grid(url)
    history = History(first, grid)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    folder = ROOT / options["output_dir"] / f"{mode}-{stamp}"
    folder.mkdir(parents=True, exist_ok=False)
    if mode == "suche":
        source = history if options["source"] == "db" else History(*live_grid(length, CONTEXT[kind]))
        document = search(history, source, length, kind, rules, folder)
    else:
        document = backtest_report(history, rules, length, config["backtest"], folder)
    report = folder / "ergebnis.html"
    report.write_text(document, encoding="utf-8")
    print(f"Bericht: {report.resolve()}")
    if options["open_result"]:
        if os.name == "nt":
            os.startfile(report.resolve())
        else:
            webbrowser.open(report.resolve().as_uri())
    return report


if __name__ == "__main__":
    try:
        with (ROOT / "strategie.toml").open("rb") as file:
            run(tomllib.load(file))
    except (OSError, ValueError, KeyError, TypeError, psycopg.Error, zipfile.BadZipFile,
            subprocess.SubprocessError) as error:
        sys.exit(f"Quant: {error}")
