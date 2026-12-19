"""Official Germany-wide HNO (ENT) hospital directory via Bundes-Klinik-Atlas Open Data."""

from __future__ import annotations

import csv
import io
import math
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

OPEN_DATA_PAGE = "https://bundes-klinik-atlas.de/open-data/"
FALLBACK_ZIP_URL = (
    "https://bundes-klinik-atlas.de/fileadmin/dataextracts/"
    "Bundes-Klinik-Atlas_Datenexport_20261215.zip"
)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

BUNDESLAND_NAMES: dict[str, str] = {
    "BA": "Bayern",
    "BW": "Baden-Württemberg",
    "BY": "Bayern",
    "BE": "Berlin",
    "BB": "Brandenburg",
    "HB": "Bremen",
    "HH": "Hamburg",
    "HE": "Hessen",
    "MV": "Mecklenburg-Vorpommern",
    "NI": "Niedersachsen",
    "NW": "Nordrhein-Westfalen",
    "RP": "Rheinland-Pfalz",
    "SL": "Saarland",
    "SN": "Sachsen",
    "ST": "Sachsen-Anhalt",
    "SH": "Schleswig-Holstein",
    "TH": "Thüringen",
}

REFERENCE_CITIES: dict[str, tuple[float, float]] = {
    "Magdeburg": (52.1205, 11.6276),
    "Berlin": (52.5200, 13.4050),
    "Braunschweig": (52.2689, 10.5268),
    "Halle (Saale)": (51.4969, 11.9688),
    "Hannover": (52.3759, 9.7320),
    "Leipzig": (51.3397, 12.3731),
    "Hamburg": (53.5511, 9.9937),
    "Bremen": (53.0793, 8.8017),
    "Dresden": (51.0504, 13.7373),
    "Köln": (50.9375, 6.9603),
    "Düsseldorf": (51.2277, 6.7735),
    "Frankfurt am Main": (50.1109, 8.6821),
    "Stuttgart": (48.7758, 9.1829),
    "München": (48.1351, 11.5820),
    "Nürnberg": (49.4521, 11.0767),
}


def _to_float(val: str | None) -> float | None:
    if not val:
        return None
    try:
        return float(str(val).replace(",", ".").strip())
    except ValueError:
        return None


def _to_int(val: str | None) -> int:
    f = _to_float(val)
    return int(round(f)) if f is not None else 0


def haversine_km(lat1: float | None, lon1: float | None, lat2: float, lon2: float) -> float | None:
    if lat1 is None or lon1 is None:
        return None
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.asin(math.sqrt(a)), 1)


def discover_latest_zip_url() -> str:
    """Inspect Bundes-Klinik-Atlas Open Data page for the newest ZIP export."""
    try:
        req = urllib.request.Request(OPEN_DATA_PAGE, headers=HEADERS)
        html = urllib.request.urlopen(req, timeout=20).read().decode("utf-8", "ignore")
        links = re.findall(
            r'href=["\']([^"\']*Bundes-Klinik-Atlas_Datenexport_[^"\']+\.zip)["\']',
            html,
            flags=re.IGNORECASE,
        )
        if links:
            href = sorted(links)[-1]
            if href.startswith("/"):
                return f"https://bundes-klinik-atlas.de{href}"
            return href
    except Exception:
        pass
    return FALLBACK_ZIP_URL


def fetch_and_parse_hno_clinics() -> dict[str, Any]:
    """Download Bundes-Klinik-Atlas ZIP export and extract all HNO clinics."""
    zip_url = discover_latest_zip_url()
    req = urllib.request.Request(zip_url, headers=HEADERS)
    raw = urllib.request.urlopen(req, timeout=60).read()

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        xml_candidates = [
            n
            for n in zf.namelist()
            if n.lower().endswith(".xml") and "__macosx" not in n.lower()
        ]
        if not xml_candidates:
            raise RuntimeError("Keine XML-Datei im Bundes-Klinik-Atlas Export gefunden.")
        xml_name = xml_candidates[0]
        xml_bytes = zf.read(xml_name)

    root = ET.fromstring(xml_bytes)
    clinics: list[dict[str, Any]] = []

    for standort in root.findall("Standort"):
        fabs = standort.findall("./Fachabteilungen/Fachabteilung")
        hno_fabs = []
        for fab in fabs:
            fab_id = (fab.attrib.get("FABID") or "").strip()
            bez = (fab.attrib.get("Bezeichnung") or "").strip()
            if fab_id.startswith("26") or "ohren" in bez.lower():
                hno_fabs.append(
                    {
                        "fabid": fab_id,
                        "bezeichnung": bez,
                        "faelle": _to_int(fab.attrib.get("AnzahlFaelle")),
                    }
                )
        if not hno_fabs:
            continue

        k = standort.find("StandortKontaktDaten")
        if k is None:
            continue
        ka = k.attrib
        s = standort.find("StandortStrukturDaten")
        sa = s.attrib if s is not None else {}

        name = (ka.get("Name") or "").strip()
        land_code = (ka.get("Land") or "").strip().upper()
        bundesland = BUNDESLAND_NAMES.get(land_code, land_code or "Unbekannt")
        ort = (ka.get("Ort") or "").strip()
        plz = (ka.get("PLZ") or "").strip()
        strasse = (ka.get("Strasse") or "").strip()
        url = (ka.get("URL") or "").strip()
        if url and not url.startswith(("http://", "https://")):
            url = "https://" + url

        hno_faelle = sum(x["faelle"] for x in hno_fabs)
        name_l = name.lower()
        ist_uniklinik = any(
            kw in name_l for kw in ("universitäts", "uniklinik", "charité", "medizinische hochschule")
        )
        if ist_uniklinik or hno_faelle >= 1500:
            groesse = "Groß / Hauptabteilung (>1.500 Fälle)"
        elif hno_faelle >= 500:
            groesse = "Mittel (500–1.500 Fälle)"
        else:
            groesse = "Klein / Belegabteilung (<500 Fälle)"

        certs = [
            (z.attrib.get("Name") or "").strip()
            for z in standort.findall("./Zertifizierungen/Zertifikat")
            if (z.attrib.get("Name") or "").strip()
        ]
        hno_certs = [
            c
            for c in certs
            if any(
                kw in c.lower()
                for kw in ("kopf-hals", "cochlea", "tumor", "onko", "hno", "schilddr")
            )
        ]

        stoid = (ka.get("STOID") or f"{plz}_{name}").strip()
        klinik_atlas_url = (
            f"https://bundes-klinik-atlas.de/krankenhaussuche/krankenhaus/{stoid}/"
            if stoid.isdigit()
            else ""
        )
        search_query = urllib.request.quote(f"{name} {ort} HNO Chefarzt")
        clinics.append(
            {
                "stoid": stoid,
                "name": name,
                "bundesland_code": land_code,
                "bundesland": bundesland,
                "strasse": strasse,
                "plz": plz,
                "ort": ort,
                "telefon": (ka.get("Telefon") or "").strip(),
                "email": (ka.get("EMail") or "").strip(),
                "url": url,
                "klinik_atlas_url": klinik_atlas_url,
                "traeger": (ka.get("TraegerArt") or "").strip(),
                "betten_gesamt": _to_int(sa.get("AnzahlBetten")),
                "faelle_gesamt": _to_int(sa.get("AnzahlFaelle")),
                "hno_faelle": hno_faelle,
                "hno_abteilungen": hno_fabs,
                "ist_uniklinik": ist_uniklinik,
                "groesse": groesse,
                "zertifikate_hno": hno_certs,
                "lat": _to_float(ka.get("Breitengrad")),
                "lon": _to_float(ka.get("Laengengrad")),
                "google_chefarzt_url": f"https://www.google.com/search?q={search_query}",
            }
        )

    clinics.sort(key=lambda c: (-c["hno_faelle"], c["bundesland"], c["ort"], c["name"]))
    return {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "source_url": zip_url,
        "xml_file": xml_name,
        "total": len(clinics),
        "clinics": clinics,
    }


def export_clinics_csv(clinics: list[dict[str, Any]], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "stoid",
        "name",
        "bundesland",
        "plz",
        "ort",
        "strasse",
        "hno_faelle",
        "groesse",
        "ist_uniklinik",
        "telefon",
        "email",
        "url",
        "hno_url",
        "hno_url_type",
        "traeger",
        "zertifikate_hno",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        for c in clinics:
            writer.writerow(
                {
                    "stoid": c.get("stoid", ""),
                    "name": c.get("name", ""),
                    "bundesland": c.get("bundesland", ""),
                    "plz": c.get("plz", ""),
                    "ort": c.get("ort", ""),
                    "strasse": c.get("strasse", ""),
                    "hno_faelle": c.get("hno_faelle", 0),
                    "groesse": c.get("groesse", ""),
                    "ist_uniklinik": "Ja" if c.get("ist_uniklinik") else "Nein",
                    "telefon": c.get("telefon", ""),
                    "email": c.get("email", ""),
                    "url": c.get("url", ""),
                    "hno_url": c.get("hno_url", ""),
                    "hno_url_type": c.get("hno_url_type", ""),
                    "traeger": c.get("traeger", ""),
                    "zertifikate_hno": ", ".join(c.get("zertifikate_hno", [])),
                }
            )


def enrich_distances(
    clinics: list[dict[str, Any]], ref_city: str = "Magdeburg"
) -> list[dict[str, Any]]:
    coords = REFERENCE_CITIES.get(ref_city, REFERENCE_CITIES["Magdeburg"])
    out = []
    for c in clinics:
        item = dict(c)
        item["entfernung_km"] = haversine_km(c.get("lat"), c.get("lon"), coords[0], coords[1])
        q = urllib.request.quote(f"{item.get('name', '')} {item.get('ort', '')} HNO Chefarzt")
        item["google_chefarzt_url"] = f"https://www.google.com/search?q={q}"
        out.append(item)
    return out
