# HNO Klinik- & Stellen-Finder Deutschland

Kostenlose, statische Web-App (GitHub Pages) für Ärztinnen und Ärzte in Weiterbildung **Hals-, Nasen-, Ohrenheilkunde (HNO)** in Deutschland:

- **Alle ~466 deutschen Kliniken mit HNO-Fachabteilung** (offizielle Daten des [Bundes-Klinik-Atlas Open Data](https://bundes-klinik-atlas.de/open-data/), inkl. Fallzahlen, Uniklinik-Kennzeichnung, Kopf-Hals-Tumor-/Cochlea-Zertifikate, Entfernungsberechnung ab 15 Referenzstädten)
- **Direkte HNO-Abteilungslinks** (`🏥 HNO-Abteilung` bzw. `🔎 HNO-Seite suchen` als Fallback), dazu Chefarzt-Suche, Klinik-Website und Klinik-Atlas-Profil
- **Live Assistenzarzt-Stellenradar** über die öffentliche Jobbörse-API der Bundesagentur für Arbeit + Direktlinks zu Deutsches Ärzteblatt, PraktischArzt, medi-jobs, StepStone und Kliniken.de
- **Tägliche automatische Aktualisierung** über GitHub Actions (`docs/data/`)
- **100 % privat ohne Server & ohne API-Key**: Optionale Klinik-Merkliste (Status) wird ausschließlich lokal im eigenen Browser (`localStorage`) gespeichert.

## Live-Seite

`https://ehsanmet.github.io/hno-klinik-finder/`

*(In GitHub: `Settings -> Pages -> Build and deployment -> Deploy from a branch -> main / docs`)*

## Lokal testen oder Daten manuell aktualisieren

```bash
python scripts/build_pages_data.py
python -m http.server 8000 -d docs
```
