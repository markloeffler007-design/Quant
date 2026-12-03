# Quant · Bitcoin-Sequenzsuche

Quant speichert historische BTC/USDT-Kerzen im 5-Minuten-Takt und findet zu 40 eingegebenen Renditen die ähnlichsten historischen Verläufe. Das Diagramm zeigt für jeden Treffer auch, wie sich der Kurs in den folgenden 20 Kerzen entwickelt hat.

## Start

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
