# Quant · Bitcoin-Sequenzsuche

Quant speichert historische BTC/USDT-Kerzen im 5-Minuten-Takt und findet zu 40 eingegebenen Renditen die ähnlichsten historischen Verläufe. Das Diagramm zeigt für jeden Treffer auch, wie sich der Kurs in den folgenden 20 Kerzen entwickelt hat.

## In VS Code mit einem Klick starten

1. Öffne den Projektordner in VS Code. Wähle in der Python-Erweiterung einen Interpreter ab Python 3.11.
2. Öffne **`start.py`** und klicke oben rechts auf **▶ Python-Datei ausführen**. Docker mit Compose muss installiert sein. Unter Windows versucht der Starter, bei Bedarf auch Docker Desktop zu starten.
3. Der Starter verwendet die Verbindung aus `.env`, richtet fehlende Python-Pakete in der Projektumgebung ein und öffnet den Ergebnisbericht. Bei weiteren Abfragen genügt derselbe Klick.

Die Voreinstellung sucht anhand der letzten 40 abgeschlossenen BTC/USDT-Kerzen von Binance. Sie nutzt die bereits importierte BTC-Historie, lernt vier Zeitgewichte und speichert Bericht und PNG pro Lauf in einem neuen Unterordner von `Diagramme`. Der Bericht zeigt die zeitlich getrennten Treffer, ihre Nettorenditen, das gewichtete Mittel, die Gewinnhäufigkeit, das untere 10-%-Quantil sowie das simulierte Signal **Long** oder **Abwarten**. Es handelt sich um eine Auswertung ohne Orderanbindung.

### Einstellungen und Marktdaten

Ändere die Werte in **`strategie.toml`** im Editor und starte wieder `start.py`.

| Ziel | Einstellung |
|---|---|
| Suche anhand der jüngsten gespeicherten Kerzen | `[run] source = "db"` |
| Kürzere Eingabe bei gleicher Haltedauer | `length = 12` oder `24` |
| ETH, OHLCV und historische Referenzpreise ergänzen | `mode = "daten"`, Zeitraum unter `[data]` festlegen. Danach auf `"suche"` oder `"backtest"` zurückstellen. |
| Modelle auf späteren Zeiträumen vergleichen | `mode = "backtest"` |
| Ausgabe ändern | `output_dir` oder `open_result` unter `[run]` ändern |

Der Datenmodus lädt BTC/USDT und ETH/USDT aus denselben prüfsummengesicherten Binance-Spot-Archiven. Er speichert vollständige 5-Minuten-OHLC-Kurse, Basis- und Quotierungsvolumen sowie das Taker-Kaufvolumen in USDT in der zusätzlichen Tabelle `market_bars`. BTC-Renditen und pgvector-Sequenzen werden im selben Datenbankvorgang pro Archiv aktualisiert. Zeitlücken werden erhalten. Für lokale ZIPs beider Symbole kann `archive_dir` gesetzt werden. Bei leerer BTC-Datenbank lädt der Starter zunächst den unter `bootstrap_days` eingestellten Zeitraum. Bei Suche oder Backtest mit ETH- oder Marktmerkmalen ergänzt der Starter mit `auto_enrich = true` eine vollständig fehlende BTC-OHLCV- bzw. ETH-Historie im vorhandenen BTC-Zeitraum (begrenzt durch die Datumsangaben). Bei einer mehrjährigen Historie kann dieser einmalige Import dauern. Teilweise importierte Zeiträume kannst du im Datenmodus gezielt vervollständigen. Ein bestehender BTC-Import ist sofort für `equal`, `blocks`, `hour` und `nn` nutzbar. `eth` und `market` brauchen ergänzte, zeitgleiche Marktdaten.

### Distanz, Kosten und Lernverfahren

- **equal** verwendet die mittlere quadratische Abweichung der 5-Minuten-Renditen mit gleichen Zeitgewichten. **blocks** lernt nichtnegative Gewichte mit Summe eins für vier gleich lange Abschnitte vom ältesten zum neuesten. Die Strategiesuche liest die PostgreSQL-Historie und prüft die Fenster mit NumPy unter der jeweils gelernten Metrik. Sie wählt bis zu 50 Treffer in Distanzreihenfolge, deren gesamte Eingabe- und Folgefenster sich gegenseitig und mit der Eingabe zeitlich nicht überschneiden.
- **hour** ergänzt Rendite und realisierte Volatilität der letzten vollständig abgeschlossenen UTC-Stunde. **eth** ergänzt die BTC-minus-ETH-Rendite über 30 Minuten. **market** ergänzt zusätzlich Kerzenspanne, logarithmisches relatives Quote-Volumen gegenüber den vorangegangenen zwölf Kerzen und Taker-Kaufanteil. Die Kontextskalen sind in `strategy.py` explizit festgelegt. Fehlende Merkmale bleiben fehlend.
- **nn** ist eine optionale Vergleichsvariante zu **hour**. Ein kleines Netz mit vier versteckten Einheiten leitet aus Stundentrend und -volatilität für jede einzelne Eingabekerze ein Gewicht ab. Globale Gewichte und NN lernen durch den Huber-Fehler der geschätzten gegenüber der später realisierten Abfragerendite. Im Training dienen zunächst mit Gleichgewichtung gefundene Nachbarn als Kandidaten. Bei Kalibrierung, Test und Suche wird die gesamte zulässige Historie neu gewichtet durchsucht.
- Der angenommene Long-Trade läuft vom Open der nächsten Kerze bis zum Close der 20. Folgekerze (100 Minuten). Die Beispielkosten betragen 10 Basispunkte Gebühr und 2 Basispunkte Slippage je Seite plus 2 Basispunkte voller Spread, zusammen **0,26 %**. Passe sie unter `[rules]` an. Bei älteren Datensätzen ohne OHLC wird die Bruttorendite durch Verkettung der 20 Kerzenrenditen angenähert. Der Bericht weist diese Fälle aus. Aus tatsächlichen Open-/Close-Kursen abgeleitete Ausführungen bleiben ebenfalls Simulationen.
- Die Prognose ist ein distanzgewichteter Mittelwert der Nettoausgänge. Die Gewichte fallen exponentiell mit der quadrierten Distanz. Ein Einstieg erfordert genügend getrennte Treffer und einen Treffer-Radius innerhalb des 90-%-Quantils früherer Kalibrierungsfälle. Die Kalibrierung vergleicht den konfigurierten Puffer mit zwei stärkeren Puffern (+0,05 und +0,15 Prozentpunkte) und Cash. Für eine Freigabe müssen mindestens drei Kalibrierungstrades und ein positives Kalibrierungsergebnis vorliegen. Ohne ausreichende Daten zeigt der Bericht **Abwarten**.

### Walk-forward-Auswertung

Pro Testabschnitt erfolgen Training und danach Kalibrierung an früheren Zeitpunkten. Zwischen den Stichproben verschiedener Phasen liegt Platz für 40 Eingabe- und 20 Folgekerzen. Ein Vergleichstreffer muss samt seinem Ausgang vor dem Eingabefenster bekannt sein. Während eines Testabschnitts bleiben Modell und Schwellen fest. Neu abgeschlossene Historie darf als Vergleichsfall hinzukommen. Es gibt höchstens eine offene Position pro Variante.

Die Grundeinstellung testet drei aufeinanderfolgende Abschnitte mit jeweils 96 Entscheidungen im Abstand von 289 Kerzen. Das ist eine zeitlich wandernde Stichprobe von rund 289 Tagen. Mit `step_bars = 1` wird jede Kerze im gewählten Stichprobenumfang geprüft. Mit `history_days = 0` steht bei jedem Schritt die gesamte bis dahin bekannte Datenbasis zur Verfügung. Längere Stichproben erhöhen die Rechenzeit.

Verglichen werden 12/24/40 Kerzen mit gleichen Gewichten, die ausgewählten Modelle und eine Long/Cash-Momentumregel mit identischer Haltedauer und Kosten. Der HTML-Bericht und die CSV-Dateien zeigen pro Abschnitt Datenabdeckung, Trades, Nettoergebnis und Drawdown anhand der 5-Minuten-Schlusskurse. Unbewertbare eröffnete Trades machen die Rendite und den Drawdown des betreffenden Abschnitts unbestimmt. Vergleiche Modelle anhand gleich gut abgedeckter Zeiträume. Die realisierten Ergebnisse stehen im Backtest-Bericht nach dem Lauf auf deiner Datenbank.

## Manuelle Einrichtung

Voraussetzungen sind Docker mit Compose v2 und Python ab 3.11.

```bash
docker compose up -d --wait
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Die mitgelieferte `.env` setzt den lokalen PostgreSQL-Port auf `15432`. Docker Compose und die Python-Skripte lesen diese Datei automatisch. Datenbank, Benutzer und lokales Standardpasswort heißen `quant`. Umgebungsvariablen haben Vorrang. Mit `DATABASE_URL` kannst du für die Python-Skripte eine vollständige alternative Verbindung angeben.

`docker compose down` stoppt die Datenbank. Das Volume mit den importierten Kerzen bleibt erhalten. Das SQL-Schema wird beim ersten Start mit leerem Volume initialisiert.

## Historische Kurse importieren

```bash
python import_prices.py
```

Der Standardimport umfasst rund drei Jahre bis einschließlich vorgestern (UTC). Das öffentliche Binance-Spot-Archiv benötigt keinen API-Schlüssel. Der Import prüft die SHA-256-Summe jeder ZIP-Datei und nutzt Monatsarchive, soweit sie verfügbar sind. Der Zeitraum kann auch explizit angegeben werden. `--end` ist exklusiv.

```bash
python import_prices.py --start 2024-12-31 --end 2025-01-03
```

Für Downloads muss `data.binance.vision` erreichbar sein. Alternativ kann `--archive-dir /pfad/zu/archiven` einen lokalen Ordner mit den Originaldateien `BTCUSDT-5m-YYYY-MM.zip` bzw. `BTCUSDT-5m-YYYY-MM-DD.zip` und ihren gleichnamigen `.zip.CHECKSUM`-Dateien verwenden.

Der Import sortiert die Kerzen jedes Archivs nach ihrem Startzeitpunkt und übernimmt doppelte Renditen für denselben Zeitpunkt nur einmal. Fehlerhafte Zeilen überspringt er. Bei widersprüchlichen Renditen für einen Zeitpunkt lässt er diesen Zeitpunkt aus. Pro betroffenem Archiv meldet er die Anzahl auffälliger Zeilen sowie die erste Zeilennummer und Ursache. Zeitliche Lücken bleiben erhalten.

Die Rendite jeder Kerze beträgt `(Schlusskurs / Eröffnungskurs − 1) × 100`. `btc_candles` speichert diese Rendite unter dem UTC-Zeitstempel der Kerzeneröffnung. Für jeden lückenlosen Block von 60 Kerzen speichert `btc_sequences` den Startzeitstempel als Primärschlüssel, die ersten 40 Renditen als `embedding` und die nächsten 20 als `next_returns`. Der nächste Block beginnt eine Kerze später. Wiederholte Importe erzeugen keine Duplikate. Bei benachbarten Zeiträumen entstehen auch Sequenzen über die Importgrenze hinweg.

## Ähnliche Sequenzen suchen

### Automatisch mit den letzten 40 Kerzen

```powershell
python .\search_latest.py
```

Das Skript holt die letzten 40 abgeschlossenen 5-Minuten-Kerzen für BTC/USDT von der öffentlichen Binance-Spot-API (`data-api.binance.vision`), berechnet die prozentuale Veränderung jeder Kerze und sucht damit in der importierten Historie. Die Konsole zeigt den Eingabezeitraum in UTC und die Rangliste. Das Diagramm liegt anschließend in `matches.png`. Für die Suche kommen nur Treffer infrage, deren 20 Folgekerzen bei Beginn der Eingabe bereits abgeschlossen waren.

Mit `python search_latest.py --source db` stammen die Eingaberenditen aus den jüngsten 40 abgeschlossenen Kerzen der lokalen Datenbank. Beide Varianten benötigen eine laufende Datenbank mit importierter Historie und verwenden dieselbe `DATABASE_URL` wie der Import. Mit `--output` kannst du den Dateinamen wählen.

Mit `python search_latest.py --open` öffnet sich die Auswertung direkt. Jeder Lauf erzeugt dafür eine eigene PNG-Datei im temporären Ordner. Ein vorheriges Diagramm kann geöffnet bleiben. Wenn du zusätzlich `--output` angibst, speichert und öffnet das Skript die angegebene Datei.

### Mit eigenen Renditen

Übergib 40 Werte in Prozent, mit Dezimalpunkt und Komma als Trennzeichen. `0.12` steht für einen Anstieg um 0,12 %.

```bash
python search_sequences.py \
  --returns='0.12,-0.08,0.05,0.01,-0.03,0.07,0.02,-0.04,0.10,0.06,-0.09,0.03,0.11,0.02,-0.06,0.05,0.07,-0.02,0.04,-0.05,0.09,0.01,-0.11,0.06,0.02,0.08,-0.04,-0.01,0.07,0.03,-0.02,0.05,0.10,-0.03,0.01,-0.07,0.12,0.04,-0.06,0.02' \
  --output matches.png
```

pgvector sortiert nach der exakten euklidischen Distanz zu den ersten 40 Renditen und liefert bis zu 50 Treffer. Die Konsole zeigt deren Startzeitpunkte und Distanzen. Im Diagramm steht Grün für die kleinste Distanz innerhalb der Treffer und Dunkelrot für die größte. Die gestrichelte Linie zeigt die Eingabe, der hinterlegte Bereich ab Kerze 40 die historischen Folgekerzen. Alle Linien beginnen bei 0 % und zeigen die durch Aufzinsung kumulierte Rendite.
