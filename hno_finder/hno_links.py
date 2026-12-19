"""Polite, stdlib-only discoverer of direct HNO department landing URLs for German clinics."""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.7",
}

HNO_PAT = re.compile(
    r"(?:^|[^a-zäöüß])(hno|hals[-,\s_/]*nasen[-,\s_/]*ohren\w*|ohrenheilkunde)(?:$|[^a-zäöüß])",
    re.IGNORECASE,
)

DEPT_DIR_PAT = re.compile(
    r"(fachabteil|kliniken|abteilungen|medizin|zentren|fachbereich|leistungsangebot|spektrum|behandlung)",
    re.IGNORECASE,
)

REJECT_SUBSTRINGS: tuple[str, ...] = (
    "mailto:",
    "tel:",
    "javascript:",
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".svg",
    ".zip",
    ".doc",
    "technolog",
    "impressum",
    "datenschutz",
    "barrierefrei",
    "karriere",
    "stellen",
    "jobs",
    "bewerb",
    "presse",
    "aktuelles",
    "news",
    "veranstalt",
    "event",
    "facebook.",
    "instagram.",
    "youtube.",
    "linkedin.",
    "xing.",
    "twitter.",
    "x.com",
)

SUBPAGE_PENALTY_KEYWORDS: tuple[str, ...] = (
    "forschung",
    "studie",
    "lehre",
    "team",
    "mitarbeiter",
    "kontakt",
    "sprechstunde",
    "ambulanz",
    "station",
    "termin",
    "patienteninfo",
    "leistung",
    "krankheitsbild",
    "aktuell",
    "weiterbildung",
)

UNVERIFIED_SSL_CTX = ssl._create_unverified_context()


class _LinkParser(HTMLParser):
    """Extract (href, anchor_text) pairs, handling nested tags inside <a>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._in_a = False
        self._href = ""
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            attr_map = dict(attrs)
            href = (attr_map.get("href") or "").strip()
            if href and not href.startswith("#"):
                self._in_a = True
                self._href = href
                self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_a and data:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_a:
            text = " ".join("".join(self._buf).split())
            self.links.append((self._href, text))
            self._in_a = False
            self._href = ""
            self._buf = []


def _registrable_domain(host: str) -> str:
    host = (host or "").lower().split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def _is_rejected(url_or_text: str) -> bool:
    low = (url_or_text or "").lower()
    return any(tok in low for tok in REJECT_SUBSTRINGS)


def _fetch_bytes(url: str, timeout: int = 6, max_bytes: int = 250_000) -> tuple[str, bytes]:
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.geturl() or url, resp.read(max_bytes)
    except (urllib.error.URLError, ssl.SSLError, TimeoutError, OSError):
        req_retry = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(
            req_retry, timeout=timeout, context=UNVERIFIED_SSL_CTX
        ) as resp:
            return resp.geturl() or url, resp.read(max_bytes)


def _fetch_html(url: str, timeout: int = 6, max_bytes: int = 250_000) -> tuple[str, str]:
    try:
        final_url, raw = _fetch_bytes(url, timeout=timeout, max_bytes=max_bytes)
        return final_url, raw.decode("utf-8", "ignore")
    except Exception:
        return url, ""


def _extract_links(html_text: str, base_url: str) -> list[tuple[str, str]]:
    parser = _LinkParser()
    try:
        parser.feed(html_text)
    except Exception:
        return []
    out: list[tuple[str, str]] = []
    for raw_href, text in parser.links:
        low_href = raw_href.lower()
        if low_href.startswith(("mailto:", "tel:", "javascript:", "data:")):
            continue
        joined = urllib.parse.urljoin(base_url, raw_href)
        parsed = urllib.parse.urlsplit(joined)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        clean_url = urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")
        )
        out.append((clean_url, text))
    return out


def _score_hno_link(url: str, anchor_text: str, base_host: str) -> int:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return -999
    if _is_rejected(url) or _is_rejected(anchor_text):
        return -999

    url_target = f"{parsed.netloc} {parsed.path} {parsed.query}"
    url_hit = bool(HNO_PAT.search(url_target))
    text_hit = bool(HNO_PAT.search(anchor_text))
    if not url_hit and not text_hit:
        return -999

    base_reg = _registrable_domain(base_host)
    link_reg = _registrable_domain(parsed.netloc)
    same_reg = bool(base_reg and link_reg and base_reg == link_reg)
    if not same_reg:
        return -999

    score = 40
    if url_hit:
        score += 50
    if text_hit:
        score += 30

    path_low = parsed.path.lower()
    if any(kw in path_low for kw in SUBPAGE_PENALTY_KEYWORDS):
        score -= 25

    segments = [seg for seg in parsed.path.split("/") if seg]
    score += max(0, 20 - 4 * len(segments))
    return score


def _best_hno_candidate(
    links: list[tuple[str, str]], base_host: str
) -> tuple[int, str]:
    best_score = -999
    best_url = ""
    seen: set[str] = set()
    for url, text in links:
        key = f"{url}|{text}"
        if key in seen:
            continue
        seen.add(key)
        sc = _score_hno_link(url, text, base_host)
        if sc > best_score or (sc == best_score and len(url) < len(best_url)):
            best_score = sc
            best_url = url
    return best_score, best_url


def _fallback_search_url(clinic: dict[str, Any]) -> tuple[str, str]:
    raw_url = (clinic.get("url") or "").strip()
    if raw_url:
        host = urllib.parse.urlsplit(raw_url).netloc.lower().split(":")[0]
        if host.startswith("www."):
            host = host[4:]
        if host:
            q = urllib.parse.quote(f'site:{host} HNO OR "Hals-Nasen-Ohren"')
            return f"https://www.google.com/search?q={q}", "site_search"
    name = (clinic.get("name") or "").strip()
    ort = (clinic.get("ort") or "").strip()
    q = urllib.parse.quote(f"{name} {ort} HNO Abteilung")
    return f"https://www.google.com/search?q={q}", "web_search"


def discover_hno_url(clinic: dict[str, Any]) -> tuple[str, str]:
    """Find the most likely direct HNO department URL for a clinic, with search fallback."""
    clinic_url = (clinic.get("url") or "").strip()
    if not clinic_url:
        return _fallback_search_url(clinic)

    # Stage A: Clinic homepage
    final_home_url, home_html = _fetch_html(clinic_url, timeout=6, max_bytes=250_000)
    base_host = urllib.parse.urlsplit(final_home_url).netloc or urllib.parse.urlsplit(clinic_url).netloc
    base_reg = _registrable_domain(base_host)

    if home_html:
        home_links = _extract_links(home_html, final_home_url)
        best_score, best_url = _best_hno_candidate(home_links, base_host)
        if best_score >= 50 and best_url:
            return best_url, "direct"

        # Stage B: Departments directory pages (up to 2)
        dir_candidates: list[tuple[int, str]] = []
        seen_dir: set[str] = set()
        for url, text in home_links:
            if url in seen_dir or url.rstrip("/") == final_home_url.rstrip("/"):
                continue
            if _is_rejected(url) or _is_rejected(text):
                continue
            host = urllib.parse.urlsplit(url).netloc
            if _registrable_domain(host) != base_reg:
                continue
            combined = f"{urllib.parse.urlsplit(url).path} {text}"
            if DEPT_DIR_PAT.search(combined):
                seen_dir.add(url)
                prio = 0 if re.search(r"fachabteil|abteilungen|kliniken", combined, re.I) else 1
                dir_candidates.append((prio, len(url), url))

        dir_candidates.sort()
        all_dir_links: list[tuple[str, str]] = []
        for _, _, dir_url in dir_candidates[:2]:
            d_final, d_html = _fetch_html(dir_url, timeout=6, max_bytes=250_000)
            if d_html:
                all_dir_links.extend(_extract_links(d_html, d_final))

        if all_dir_links:
            best_score, best_url = _best_hno_candidate(all_dir_links, base_host)
            if best_score >= 50 and best_url:
                return best_url, "direct"

    # Stage C: sitemap.xml fallback
    if base_host:
        parsed_base = urllib.parse.urlsplit(final_home_url or clinic_url)
        scheme = parsed_base.scheme or "https"
        sitemap_url = f"{scheme}://{base_host}/sitemap.xml"
        _, sm_xml = _fetch_html(sitemap_url, timeout=6, max_bytes=300_000)
        if sm_xml:
            locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", sm_xml, flags=re.IGNORECASE)
            sm_links = [(loc.strip(), "") for loc in locs if HNO_PAT.search(loc)]
            best_score, best_url = _best_hno_candidate(sm_links, base_host)
            if best_score >= 50 and best_url:
                return best_url, "direct"

    return _fallback_search_url(clinic)


def enrich_hno_links(
    clinics: list[dict[str, Any]],
    cache_path: Path,
    max_workers: int = 16,
    force_refresh: bool = False,
) -> tuple[int, int, int]:
    """Attach `hno_url` and `hno_url_type` to each clinic, caching results on disk."""
    cache: dict[str, dict[str, str]] = {}
    if cache_path.exists() and not force_refresh:
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    to_crawl: list[dict[str, Any]] = []
    for c in clinics:
        key = str(c.get("stoid") or f"{c.get('plz', '')}_{c.get('name', '')}")
        if force_refresh or key not in cache or not cache[key].get("hno_url"):
            to_crawl.append(c)

    if to_crawl:
        now_str = datetime.now().strftime("%Y-%m-%d")
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {pool.submit(discover_hno_url, c): c for c in to_crawl}
            for fut in as_completed(future_map):
                c = future_map[fut]
                key = str(c.get("stoid") or f"{c.get('plz', '')}_{c.get('name', '')}")
                try:
                    hno_url, url_type = fut.result()
                except Exception:
                    hno_url, url_type = _fallback_search_url(c)
                cache[key] = {
                    "hno_url": hno_url,
                    "hno_url_type": url_type,
                    "checked_at": now_str,
                }

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        sorted_cache = {k: cache[k] for k in sorted(cache.keys())}
        cache_path.write_text(
            json.dumps(sorted_cache, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    direct_count = 0
    site_search_count = 0
    web_search_count = 0
    for c in clinics:
        key = str(c.get("stoid") or f"{c.get('plz', '')}_{c.get('name', '')}")
        entry = cache.get(key)
        if not entry:
            hno_url, url_type = _fallback_search_url(c)
        else:
            hno_url = entry.get("hno_url", "")
            url_type = entry.get("hno_url_type", "web_search")
        c["hno_url"] = hno_url
        c["hno_url_type"] = url_type
        if url_type == "direct":
            direct_count += 1
        elif url_type == "site_search":
            site_search_count += 1
        else:
            web_search_count += 1

    return direct_count, site_search_count, web_search_count
