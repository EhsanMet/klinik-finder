"""Live HNO Assistenzarzt Job Radar querying official public Arbeitsagentur API."""

from __future__ import annotations

import csv
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ARBEITSAGENTUR_URL = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
ARBEITSAGENTUR_HEADERS = {
    "X-API-Key": "jobboerse-jobsuche",
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
}

HNO_QUERIES: list[tuple[str, str]] = [
    ("Assistenzarzt HNO", "Assistenzarzt HNO"),
    ("Assistenzärztin HNO", "Assistenzärztin HNO"),
    ("Weiterbildungsassistent HNO", "Weiterbildungsassistent HNO"),
    ("Arzt in Weiterbildung HNO", "Arzt in Weiterbildung HNO"),
    ("Hals-Nasen-Ohrenheilkunde Assistenzarzt", "HNO-Heilkunde"),
    ("HNO Klinik Arzt", "HNO Klinik"),
]

SKIP_PATTERNS: tuple[str, ...] = (
    r"\boberarzt\b",
    r"\boberärztin\b",
    r"\bchefarzt\b",
    r"\bchefärztin\b",
    r"\bleitende[rn]?\s+(ober)?arzt\b",
    r"\bmfa\b",
    r"fachangestellte",
    r"\bpflege(fach|kraft|dienst)\b",
    r"gesundheits-\s+und\s+krankenpfleg",
    r"\bota\b",
    r"operationstechnische",
    r"hörakustik",
    r"hörgeräte",
    r"logopäd",
    r"audiolog",
    r"praxismanager",
    r"sekretär",
    r"\bausbildung\b",
    r"empfang",
    r"phonoaudiolog",
)

EXTERNAL_PORTALS: list[dict[str, str]] = [
    {
        "name": "Deutsches Ärzteblatt",
        "desc": "Offizieller Stellenmarkt für HNO-Assistenzärzte",
        "url": "https://aerztestellen.aerzteblatt.de/de/stellen/hals-nasen-ohrenheilkunde/assistenzarzt",
    },
    {
        "name": "PraktischArzt",
        "desc": "Assistenzarzt-Stellen HNO in Deutschland (Vollzeit)",
        "url": "https://www.praktischarzt.de/?job_type=assistenzarzt&job_category=hals-nasen-ohrenheilkunde&job_location&radius=30&employment_type=[%27Vollzeit%27]&country=[%27Deutschland%27]",
    },
    {
        "name": "medi-jobs",
        "desc": "Fachärztliche & Assistenzarzt-Stellen HNO",
        "url": "https://www.medi-jobs.de/jobsuche.php?umkreis=30&plzort=&bundesland=deutschland&land=Deutschland&berufsfeld=1&beruf=&einsatzgebiet=19&jobart=&was=&seite=1",
    },
    {
        "name": "StepStone",
        "desc": "Assistenzarzt HNO Suche",
        "url": "https://www.stepstone.de/jobs/assistenzarzt-hno",
    },
    {
        "name": "Kliniken.de",
        "desc": "Krankenhaus-Stellenbörse HNO",
        "url": "https://jobs.kliniken.de/jobs/arzt/hals-nasen-ohrenheilkunde",
    },
]


def _should_skip(title: str, beruf: str) -> bool:
    txt = f"{title} {beruf}".lower()
    # Keep ONLY postings whose title/occupation clearly targets HNO (ENT)
    if not re.search(r"hno|hals[-,\s]*nasen[-,\s]*ohren", title.lower()):
        return True
    if any(re.search(p, txt, re.IGNORECASE) for p in SKIP_PATTERNS):
        return True
    # Skip pure Facharzt postings that are not explicitly open for Assistenzarzt / Weiterbildung
    if re.search(r"\bfacharzt\b|\bfachärztin\b", txt) and not re.search(
        r"assistenz|weiterbildung|wbj|in weiterbildung", txt
    ):
        return True
    return False


def _score_job(title: str, employer: str, location: str, published_at: str) -> tuple[float, list[str]]:
    txt = f"{title} {employer}".lower()
    loc_l = location.lower()
    score = 5.0
    reasons: list[str] = []

    if re.search(r"assistenz|weiterbildung|wbj|berufsanfänger|einstieg", txt):
        score += 2.5
        reasons.append("Assistenzarzt / Weiterbildung (+2.5)")
    if re.search(r"hno|hals[-,\s]+nasen[-,\s]+ohren", txt):
        score += 1.5
        reasons.append("Fachrichtung HNO (+1.5)")
    if re.search(r"klinik|krankenhaus|universität|uniklinik|mvz", txt):
        score += 0.5
        reasons.append("Klinik-/Einrichtungsbezug (+0.5)")
    if any(k in loc_l for k in ("magdeburg", "sachsen-anhalt", "halle", "halberstadt", "dessau", "stendal")):
        score += 0.5
        reasons.append("Region Sachsen-Anhalt (+0.5)")
    elif any(k in loc_l for k in ("braunschweig", "hannover", "berlin", "leipzig", "potsdam")):
        score += 0.3
        reasons.append("Nahe Region (+0.3)")

    score = min(10.0, round(score, 1))
    return score, reasons


def fetch_hno_jobs(days: int = 30) -> dict[str, Any]:
    """Query public Arbeitsagentur Jobbörse API across HNO resident terms."""
    raw_items: list[dict[str, Any]] = []
    seen_refs: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    warnings: list[str] = []

    for was, label in HNO_QUERIES:
        for page in (1, 2):
            params = urllib.parse.urlencode(
                {
                    "was": was,
                    "angebotsart": 1,
                    "zeitarbeit": "false",
                    "veroeffentlichtseit": days,
                    "page": page,
                    "size": 25,
                }
            )
            url = f"{ARBEITSAGENTUR_URL}?{params}"
            try:
                req = urllib.request.Request(url, headers=ARBEITSAGENTUR_HEADERS)
                payload = json.loads(
                    urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "ignore")
                )
            except Exception as exc:
                warnings.append(f"Abfrage '{was}' (Seite {page}): {exc}")
                break

            items = payload.get("ergebnisliste") or payload.get("stellenangebote") or []
            if not items:
                break

            for item in items:
                if item.get("stellenangebotsart") and item.get("stellenangebotsart") != "ARBEIT":
                    continue
                refnr = str(item.get("referenznummer") or item.get("refnr") or "").strip()
                titel = str(item.get("stellenangebotsTitel") or item.get("titel") or "").strip()
                firma = str(item.get("firma") or item.get("arbeitgeber") or "Unbekannte Klinik").strip()
                beruf = str(item.get("hauptberuf") or item.get("beruf") or "").strip()
                if not refnr or not titel:
                    continue
                if _should_skip(titel, beruf):
                    continue

                pair = (firma.lower(), titel.lower())
                if refnr in seen_refs or pair in seen_pairs:
                    continue
                seen_refs.add(refnr)
                seen_pairs.add(pair)

                locs = item.get("stellenlokationen") or []
                addr = (locs[0] or {}).get("adresse") or {} if (locs and isinstance(locs, list)) else (item.get("arbeitsort") or {})
                plz = str(addr.get("plz") or "").strip()
                ort = str(addr.get("ort") or "").strip()
                region = str(addr.get("region") or "").strip().title()
                strasse = str(addr.get("strasse") or "").strip()
                location = ort or region or "Deutschland"
                if ort and region and region.lower() not in ort.lower():
                    location = f"{ort} ({region})"

                published_at = str(
                    item.get("datumErsteVeroeffentlichung")
                    or item.get("aenderungsdatum")
                    or item.get("aktuelleVeroeffentlichungsdatum")
                    or ""
                ).strip()[:10]
                ext_url = str(item.get("externeUrl") or "").strip()
                apply_url = ext_url or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
                aa_url = f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"

                score, reasons = _score_job(titel, firma, location, published_at)
                raw_items.append(
                    {
                        "refnr": refnr,
                        "titel": titel,
                        "firma": firma,
                        "plz": plz,
                        "ort": ort,
                        "strasse": strasse,
                        "bundesland": region,
                        "location": location,
                        "published_at": published_at,
                        "url": apply_url,
                        "aa_url": aa_url,
                        "query_source": label,
                        "score": score,
                        "reasons": reasons,
                    }
                )

            if len(items) < 25:
                break

    raw_items.sort(key=lambda j: (j["score"], j["published_at"]), reverse=True)
    return {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "days": days,
        "total": len(raw_items),
        "jobs": raw_items,
        "warnings": warnings,
        "portals": EXTERNAL_PORTALS,
    }


def export_jobs_csv(jobs: list[dict[str, Any]], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "score",
        "firma",
        "titel",
        "location",
        "published_at",
        "url",
        "refnr",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        for j in jobs:
            writer.writerow({k: j.get(k, "") for k in fieldnames})
