"""Build static JSON and CSV datasets for the GitHub Pages HNO Klinik- & Stellen-Finder."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from hno_finder.clinics import (
    BUNDESLAND_NAMES,
    export_clinics_csv,
    fetch_and_parse_hno_clinics,
)
from hno_finder.hno_links import enrich_hno_links
from hno_finder.jobs import EXTERNAL_PORTALS, fetch_hno_jobs


def _normalize_clinic(c: dict) -> dict:
    land_code = str(c.get("bundesland_code") or "").strip().upper()
    if land_code:
        c["bundesland_code"] = land_code
        c["bundesland"] = BUNDESLAND_NAMES.get(land_code, c.get("bundesland") or land_code)
    stoid = str(c.get("stoid") or "").strip()
    if stoid.isdigit() and not c.get("klinik_atlas_url"):
        c["klinik_atlas_url"] = (
            f"https://bundes-klinik-atlas.de/krankenhaussuche/krankenhaus/{stoid}/"
        )
    elif "klinik_atlas_url" not in c:
        c["klinik_atlas_url"] = ""
    return c


def main() -> int:
    parser = argparse.ArgumentParser(description="Build docs/data files for GitHub Pages.")
    parser.add_argument(
        "--skip-clinics-fetch",
        action="store_true",
        help="Reuse existing docs/data/hno_kliniken.json or seed_data/hno_kliniken.json instead of downloading Bundes-Klinik-Atlas.",
    )
    parser.add_argument(
        "--refresh-links",
        action="store_true",
        help="Re-crawl all clinic websites for HNO department links instead of using cache.",
    )
    parser.add_argument(
        "--jobs-days",
        type=int,
        default=30,
        help="Lookback window in days for Arbeitsagentur HNO job queries (default: 30).",
    )
    args = parser.parse_args()

    data_dir = ROOT_DIR / "docs" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    clinics_json_path = data_dir / "hno_kliniken.json"
    clinics_csv_path = data_dir / "alle_hno_kliniken_deutschland.csv"
    cache_path = data_dir / "hno_urls_cache.json"
    jobs_json_path = data_dir / "hno_stellen.json"

    clinics_payload: dict | None = None
    if not args.skip_clinics_fetch:
        try:
            clinics_payload = fetch_and_parse_hno_clinics()
        except Exception as exc:
            print(f"[WARN] Bundes-Klinik-Atlas Download fehlgeschlagen: {exc}")

    if clinics_payload is None:
        fallback_candidates = [clinics_json_path, ROOT_DIR / "seed_data" / "hno_kliniken.json"]
        for cand in fallback_candidates:
            if cand.exists():
                clinics_payload = json.loads(cand.read_text(encoding="utf-8"))
                print(f"[INFO] Fallback-Klinikdaten geladen aus: {cand}")
                break

    if not clinics_payload or not clinics_payload.get("clinics"):
        raise RuntimeError("Keine Klinikdaten verfügbar.")

    clinics = [_normalize_clinic(c) for c in clinics_payload["clinics"]]
    direct_count, site_search_count, web_search_count = enrich_hno_links(
        clinics,
        cache_path=cache_path,
        max_workers=16,
        force_refresh=args.refresh_links,
    )

    clinics_payload["clinics"] = clinics
    clinics_payload["total"] = len(clinics)
    clinics_payload["direct_links"] = direct_count
    clinics_payload["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")

    clinics_json_path.write_text(
        json.dumps(clinics_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    export_clinics_csv(clinics, clinics_csv_path)

    jobs_payload = fetch_hno_jobs(days=args.jobs_days)
    if not jobs_payload.get("jobs") and jobs_payload.get("warnings") and jobs_json_path.exists():
        print("[WARN] Arbeitsagentur API lieferte Warnungen und 0 Stellen; behalte bisherige Stellen.")
        existing_jobs = json.loads(jobs_json_path.read_text(encoding="utf-8"))
        existing_jobs["portals"] = EXTERNAL_PORTALS
        existing_jobs["warnings"] = jobs_payload.get("warnings", [])
        jobs_payload = existing_jobs
    else:
        jobs_payload["portals"] = EXTERNAL_PORTALS

    jobs_json_path.write_text(
        json.dumps(jobs_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    bundeslaender = sorted({c.get("bundesland", "") for c in clinics if c.get("bundesland")})
    print(
        f"[OK] Kliniken: {len(clinics)} | Bundesländer: {len(bundeslaender)} | "
        f"Direkte HNO-Links: {direct_count} | Site-Suche: {site_search_count} | Web-Suche: {web_search_count} | "
        f"Aktuelle HNO-Stellen: {jobs_payload.get('total', 0)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
