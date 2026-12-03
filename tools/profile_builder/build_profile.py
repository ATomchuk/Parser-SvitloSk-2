"""Build data/reference/community-profile.json and SOURCES.md from open data.

Combines:
1. KATOTTG registry JSON (official codes for UA68040390000011141).
2. Canonical 22 starostynski okruhy structure (docs/03-community-profile.md).
3. OpenStreetMap Overpass API settlement polygons & street names (geometry is
   used strictly in-memory for spatial verification and NEVER written to output).
4. Official hoe.com.ua REM #12 street autocomplete directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import socket
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests
import urllib3.util.connection as urllib3_conn
from jsonschema import Draft202012Validator, FormatChecker
from lxml import html as lxml_html

ROOT = Path(__file__).resolve().parent.parent.parent
CACHE_DIR = ROOT / "tmp" / "forge_cache"
REF_DIR = ROOT / "data" / "reference"
SCHEMAS_DIR = ROOT / "schemas"
FIXTURE_PLANNED = (
    ROOT / "tests" / "fixtures" / "raw" / "eventlist_planned_rem12_current" / "response.html"
)
KYIV_TZ = ZoneInfo("Europe/Kyiv")

KATOTTG_URL = "https://raw.githubusercontent.com/kaminarifox/katottg-json/main/katottg.json"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OVERPASS_ENDPOINTS = (
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass-api.de/api/interpreter",
)
HOE_BASE_URL = "https://hoe.com.ua"
USER_AGENT = (
    "Parser-SvitloSk2-Forge/0.1 (+https://github.com/ATomchuk/Parser-SvitloSk-2; "
    "offline open-data community profile builder)"
)

COMMUNITY_ID = "UA68040390000011141"
ADMIN_CENTER_ID = "UA68040390010084208"
ADMIN_CENTER_NAME = "Старокостянтинів"
COMMUNITY_TAG = "Старокостянтинівська громада"

# VRU renaming not yet reflected in 2024-01 KATOTTG snapshot
SETTLEMENT_RENAMES: dict[str, tuple[str, list[str]]] = {
    "UA68040390500019596": (
        "Березівка",
        ["березівка", "с. березівка", "першотравневе", "с. першотравневе"],
    ),
}

# Canonical 22 starostynski okruhy -> 66 villages (docs/03-community-profile.md §2)
OKRUHY_SPEC: list[tuple[str, str, list[str]]] = [
    ("baglaivskyi", "Баглаївський старостинський округ", ["Баглаї", "Ємці", "Загірне", "Лажева"]),
    (
        "bereznenskyi",
        "Березненський старостинський округ",
        ["Березне", "Березівка", "Бутівці", "Вербівочка", "Лисинці", "Нападівка", "Пихтії"],
    ),
    (
        "velykomatsevytskyi",
        "Великомацевицький старостинський округ",
        ["Великі Мацевичі", "Круча", "Малі Мацевичі", "Раштівка"],
    ),
    (
        "velykocherniatynskyi",
        "Великочернятинський старостинський округ",
        ["Великий Чернятин", "Малий Чернятин", "Оріхівка"],
    ),
    ("verborodynskyi", "Вербородинський старостинський округ", ["Вербородинці", "Гнатки"]),
    ("vesnianskyi", "Веснянський старостинський округ", ["Веснянка", "Караїмівка", "Ланок"]),
    (
        "volytse_kerekeshynskyi",
        "Волице-Керекешинський старостинський округ",
        ["Волиця-Керекешина", "Червона Семенівка"],
    ),
    ("voronkovetskyi", "Воронковецький старостинський округ", ["Воронківці"]),
    ("hryhorivskyi", "Григорівський старостинський округ", ["Григорівка"]),
    ("hubchanskyi", "Губчанський старостинський округ", ["Губча", "Зеленці", "Мальки", "Партинці"]),
    (
        "irshykivskyi",
        "Іршиківський старостинський округ",
        ["Іршики", "Малишівка", "Хижники", "Яремичі"],
    ),
    ("kapustynskyi", "Капустинський старостинський округ", ["Капустин"]),
    ("krasnosilskyi", "Красносільський старостинський округ", ["Красносілка", "Немирівка"]),
    (
        "ohiivskyi",
        "Огіївський старостинський округ",
        ["Громівка", "Огіївці", "Писарівка", "Половинники"],
    ),
    ("pashkovetskyi", "Пашковецький старостинський округ", ["Грибенинка", "Пашківці", "Попівці"]),
    (
        "penkivskyi",
        "Пеньківський старостинський округ",
        ["Андронівка", "Бовкуни", "Драчі", "Залісся", "Криниця", "Пеньки"],
    ),
    (
        "radkovetskyi",
        "Радковецький старостинський округ",
        ["Демківці", "Жабче", "Радківці", "Хутори"],
    ),
    ("reshnivetskyi", "Решнівецький старостинський округ", ["Решнівка"]),
    ("rosolivetskyi", "Росолівецький старостинський округ", ["Росолівці"]),
    ("samchykivskyi", "Самчиківський старостинський округ", ["Самчики", "Степок"]),
    ("sakhnovetskyi", "Сахновецький старостинський округ", ["Киселі", "Сахнівці"]),
    (
        "stetskivskyi",
        "Стецьківський старостинський округ",
        ["Дубина", "Костянець", "Кучівка", "Прохорівка", "Стецьки"],
    ),
]

_TYPE_PREFIX_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(?:вулиця\s+|вул\.\s*|вул\s+)", re.IGNORECASE), "вул."),
    (re.compile(r"^(?:провулок\s+|пров\.\s*|пров\s+|пр-к\s+)", re.IGNORECASE), "пров."),
    (re.compile(r"^(?:проспект\s+|просп\.\s*|просп\s+|пр-т\s+|пр\.\s*)", re.IGNORECASE), "просп."),
    (re.compile(r"^(?:площа\s+|пл\.\s*|пл\s+|майдан\s+)", re.IGNORECASE), "пл."),
    (re.compile(r"^(?:бульвар|б-р)\s+", re.IGNORECASE), "б-р"),
    (re.compile(r"^(?:набережна\s+|наб\.\s*|наб\s+)", re.IGNORECASE), "наб."),
    (re.compile(r"^(?:тупик\s+|туп\.\s*|туп\s+)", re.IGNORECASE), "туп."),
    (re.compile(r"^(?:шосе)\s+", re.IGNORECASE), "шосе"),
    (re.compile(r"^(?:алея)\s+", re.IGNORECASE), "алея"),
    (re.compile(r"^(?:урочище)\s+", re.IGNORECASE), "урочище"),
]

_TYPE_SUFFIX_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\s+(?:вулиця|вул\.?)$", re.IGNORECASE), "вул."),
    (re.compile(r"\s+(?:провулок|пров\.?)$", re.IGNORECASE), "пров."),
    (re.compile(r"\s+(?:проспект|просп\.?)$", re.IGNORECASE), "просп."),
    (re.compile(r"\s+(?:площа|пл\.?)$", re.IGNORECASE), "пл."),
    (re.compile(r"\s+(?:бульвар|б-р)$", re.IGNORECASE), "б-р"),
]

_UKR_LETTERS = list("абвгґдеєжзиіїйклмнопрстуфхцчшщьюя")
_UKR_SUB_CHARS = list("аеиіоуяєєюїрлнкмтвспбдгжз")


@dataclass
class StreetAccumulator:
    street_type: str
    name: str
    full_name: str
    sources: set[str] = field(default_factory=set)
    raw_variants: set[str] = field(default_factory=set)
    is_renamed: bool = False


def clean_text(text: str) -> str:
    s = unicodedata.normalize("NFC", text)
    s = re.sub(r"[’ʼ‘`]", "'", s)
    s = re.sub(r"[—–−]", "-", s)
    s = s.replace("ё", "е").replace("Ё", "Е")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def lookup_key(text: str) -> str:
    return clean_text(text).lower()


def parse_street_parts(raw: str) -> tuple[str, str, str]:
    """Return (type, name, full_name) from a raw street string."""
    s = clean_text(raw)
    s = s.strip('",;')
    for pat, abbr in _TYPE_PREFIX_PATTERNS:
        m = pat.match(s)
        if m:
            name = s[m.end() :].strip()
            return abbr, name, f"{abbr} {name}"
    for pat, abbr in _TYPE_SUFFIX_PATTERNS:
        m = pat.search(s)
        if m:
            name = s[: m.start()].strip()
            return abbr, name, f"{abbr} {name}"
    return "вул.", s, f"вул. {s}"


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch_cached_bytes(
    url: str,
    cache_name: str,
    *,
    method: str = "GET",
    data: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[bytes, Path, str]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / cache_name
    if cache_path.exists() and cache_path.stat().st_size > 0:
        raw = cache_path.read_bytes()
        return (
            raw,
            cache_path,
            datetime.fromtimestamp(cache_path.stat().st_mtime, tz=KYIV_TZ).strftime("%Y-%m-%d"),
        )

    req_headers = {"User-Agent": USER_AGENT, **(headers or {})}
    if method == "POST":
        resp = requests.post(url, data=data, headers=req_headers, timeout=timeout)
    else:
        resp = requests.get(url, headers=req_headers, timeout=timeout)
    resp.raise_for_status()
    cache_path.write_bytes(resp.content)
    return resp.content, cache_path, datetime.now(KYIV_TZ).strftime("%Y-%m-%d")


def fetch_katottg() -> tuple[dict[str, dict[str, str]], dict[str, Any]]:
    raw_bytes, cache_path, fetched_date = fetch_cached_bytes(
        KATOTTG_URL, "katottg.json", timeout=30
    )
    payload = json.loads(raw_bytes.decode("utf-8"))
    items = payload["items"]
    settlements: dict[str, dict[str, str]] = {}
    for row in items:
        if row.get("level3") != COMMUNITY_ID:
            continue
        if row.get("category") not in ("M", "C"):
            continue
        sid = str(row["level4"])
        raw_name = str(row["name"])
        settlements[sid] = {
            "settlement_id": sid,
            "category": str(row["category"]),
            "katottg_name": raw_name,
        }
    assert len(settlements) == 67, f"Expected 67 settlements in KATOTTG, got {len(settlements)}"
    source_meta = {
        "name": "КАТОТТГ (JSON-конвертація)",
        "url": KATOTTG_URL,
        "fetched_date": fetched_date,
        "sha256": sha256_file(cache_path),
        "license": "Відкриті дані України (Мінрозвитку / GitHub mirror)",
        "records": len(settlements),
        "order_date": payload.get("orderDate"),
    }
    return settlements, source_meta


def _overpass_query(query: str, cache_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / cache_name
    if cache_path.exists() and cache_path.stat().st_size > 0:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        fetched_date = datetime.fromtimestamp(cache_path.stat().st_mtime, tz=KYIV_TZ).strftime(
            "%Y-%m-%d"
        )
        return data, {
            "url": OVERPASS_ENDPOINTS[0],
            "fetched_date": fetched_date,
            "sha256": sha256_file(cache_path),
            "elements": len(data.get("elements", [])),
        }

    last_err: Exception | None = None
    for endpoint in OVERPASS_ENDPOINTS:
        for attempt in range(2):
            try:
                resp = requests.post(
                    endpoint,
                    data={"data": query},
                    headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                    timeout=90,
                )
                resp.raise_for_status()
                cache_path.write_bytes(resp.content)
                data = json.loads(resp.content.decode("utf-8"))
                return data, {
                    "url": endpoint,
                    "fetched_date": datetime.now(KYIV_TZ).strftime("%Y-%m-%d"),
                    "sha256": sha256_file(cache_path),
                    "elements": len(data.get("elements", [])),
                }
            except Exception as exc:
                last_err = exc
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"All Overpass endpoints failed for {cache_name}: {last_err}")


def _stitch_rings(way_segments: list[list[tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    """Assemble closed polygon rings from unordered boundary way segments."""
    unused = [list(seg) for seg in way_segments if len(seg) >= 2]
    rings: list[list[tuple[float, float]]] = []
    while unused:
        ring = unused.pop(0)
        changed = True
        while changed and ring[0] != ring[-1]:
            changed = False
            for idx, seg in enumerate(unused):
                if seg[0] == ring[-1]:
                    ring.extend(seg[1:])
                    unused.pop(idx)
                    changed = True
                    break
                if seg[-1] == ring[-1]:
                    ring.extend(reversed(seg[:-1]))
                    unused.pop(idx)
                    changed = True
                    break
                if seg[-1] == ring[0]:
                    ring = seg[:-1] + ring
                    unused.pop(idx)
                    changed = True
                    break
                if seg[0] == ring[0]:
                    ring = list(reversed(seg[1:])) + ring
                    unused.pop(idx)
                    changed = True
                    break
        if len(ring) >= 4:
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            rings.append(ring)
    return rings


def _point_in_ring(lon: float, lat: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _ring_area_approx(ring: list[tuple[float, float]]) -> float:
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i]
        x2, y2 = ring[i + 1]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def _strip_settlement_prefix(name: str) -> str:
    s = clean_text(name)
    s = re.sub(r"^(?:місто|село|селище|смт|м\.|с\.|с-ще)\s+", "", s, flags=re.IGNORECASE)
    return s.lower()


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def fetch_osm_streets(
    settlements: dict[str, dict[str, str]],
    canonical_names: dict[str, str],
) -> tuple[dict[str, set[str]], list[dict[str, Any]]]:
    """Fetch OSM boundaries & streets and assign each street to its settlement_id in memory."""
    q_bounds = (
        f'[out:json][timeout:60];area["katotth"="{COMMUNITY_ID}"]->.hromada;'
        '(relation(area.hromada)["boundary"="administrative"];'
        'relation(area.hromada)["place"~"city|town|village|hamlet"];'
        'way(area.hromada)["place"~"city|town|village|hamlet"];'
        'node(area.hromada)["place"~"city|town|village|hamlet"];);'
        "out geom;"
    )
    bounds_data, bounds_meta = _overpass_query(q_bounds, "osm_boundaries.json")

    q_streets = (
        f'[out:json][timeout:60];area["katotth"="{COMMUNITY_ID}"]->.hromada;'
        '(way(area.hromada)["highway"]["name"];'
        'way(area.hromada)["addr:street"];'
        'node(area.hromada)["addr:street"];);'
        "out center tags;"
    )
    streets_data, streets_meta = _overpass_query(q_streets, "osm_streets.json")

    name_to_sid: dict[str, str] = {}
    for sid, cname in canonical_names.items():
        name_to_sid[_strip_settlement_prefix(cname)] = sid
    name_to_sid["першотравневе"] = "UA68040390500019596"

    # Build polygons & fallback center nodes per settlement_id
    polygons_by_sid: dict[str, list[tuple[float, list[tuple[float, float]]]]] = {}
    centers_by_sid: dict[str, tuple[float, float]] = {}

    for el in bounds_data.get("elements", []):
        tags = el.get("tags", {})
        if tags.get("katotth") == COMMUNITY_ID:
            continue  # Skip outer hromada polygon
        el_sid: str | None = None
        kat = tags.get("katotth")
        if isinstance(kat, str) and kat in settlements:
            el_sid = kat
        else:
            nm = tags.get("name")
            if isinstance(nm, str):
                el_sid = name_to_sid.get(_strip_settlement_prefix(nm))
        if el_sid is None:
            continue

        el_type = el.get("type")
        if el_type == "node" and "lat" in el and "lon" in el:
            centers_by_sid.setdefault(el_sid, (float(el["lat"]), float(el["lon"])))
        elif el_type == "way" and "geometry" in el:
            ring = [(float(pt["lon"]), float(pt["lat"])) for pt in el["geometry"]]
            if len(ring) >= 4:
                if ring[0] != ring[-1]:
                    ring.append(ring[0])
                polygons_by_sid.setdefault(el_sid, []).append((_ring_area_approx(ring), ring))
        elif el_type == "relation" and "members" in el:
            outer_segs: list[list[tuple[float, float]]] = []
            for mem in el["members"]:
                if mem.get("type") == "way" and mem.get("role", "outer") in ("outer", ""):
                    geom = mem.get("geometry") or []
                    if len(geom) >= 2:
                        outer_segs.append([(float(pt["lon"]), float(pt["lat"])) for pt in geom])
            for ring in _stitch_rings(outer_segs):
                polygons_by_sid.setdefault(el_sid, []).append((_ring_area_approx(ring), ring))

    # Flatten polygons sorted smallest-area first (more specific village overrides broader areas)
    all_polygons: list[tuple[float, str, list[tuple[float, float]]]] = []
    for sid, poly_list in polygons_by_sid.items():
        for area, ring in poly_list:
            all_polygons.append((area, sid, ring))
    all_polygons.sort(key=lambda item: item[0])

    osm_streets: dict[str, set[str]] = {sid: set() for sid in settlements}
    for el in streets_data.get("elements", []):
        tags = el.get("tags", {})
        raw_name = tags.get("addr:street") or tags.get("name")
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        if "lat" in el and "lon" in el:
            lat, lon = float(el["lat"]), float(el["lon"])
        elif "center" in el:
            lat, lon = float(el["center"]["lat"]), float(el["center"]["lon"])
        else:
            continue

        matched_sid: str | None = None
        for _, sid, ring in all_polygons:
            if _point_in_ring(lon, lat, ring):
                matched_sid = sid
                break

        if matched_sid is None and centers_by_sid:
            # Fallback only for villages without OSM boundary polygons within 1.8 km of place node
            best_dist = 1.8
            for sid, (clat, clon) in centers_by_sid.items():
                if sid in polygons_by_sid:
                    continue
                d_km = _haversine_km(lat, lon, clat, clon)
                if d_km < best_dist:
                    best_dist = d_km
                    matched_sid = sid

        if matched_sid is not None:
            osm_streets[matched_sid].add(clean_text(raw_name))

    total_streets = sum(len(v) for v in osm_streets.values())
    metas = [
        {
            "name": "OpenStreetMap (Overpass API — полігони меж н.п.)",
            "url": bounds_meta["url"],
            "fetched_date": bounds_meta["fetched_date"],
            "sha256": bounds_meta["sha256"],
            "license": "ODbL 1.0 (© OpenStreetMap contributors; геометрія не зберігається)",
            "records": f"{len(polygons_by_sid)} н.п. з полігонами, {len(centers_by_sid)} центрів",
        },
        {
            "name": "OpenStreetMap (Overpass API — вулиці та addr:street)",
            "url": streets_meta["url"],
            "fetched_date": streets_meta["fetched_date"],
            "sha256": streets_meta["sha256"],
            "license": "ODbL 1.0 (© OpenStreetMap contributors)",
            "records": (
                f"{streets_meta['elements']} OSM-об'єктів → {total_streets} вулиць у межах ТГ"
            ),
        },
    ]
    return osm_streets, metas


def _hoe_get_json(
    session: requests.Session, path: str, params: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    time.sleep(random.uniform(0.12, 0.25))
    resp = session.get(f"{HOE_BASE_URL}{path}", params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def fetch_hoe_rem12_streets(
    settlements: dict[str, dict[str, str]],
    canonical_names: dict[str, str],
) -> tuple[dict[str, set[str]], dict[str, Any]]:
    """Fetch official hoe.com.ua street directory for all 67 settlements."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / "hoe_rem12_streets.json"
    if cache_path.exists() and cache_path.stat().st_size > 0:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        fetched_date = datetime.fromtimestamp(cache_path.stat().st_mtime, tz=KYIV_TZ).strftime(
            "%Y-%m-%d"
        )
        out = {sid: set(cached.get("streets", {}).get(sid, [])) for sid in settlements}
        return out, {
            "name": "АТ «Хмельницькобленерго» (довідник вулиць /settlements і /streets)",
            "url": f"{HOE_BASE_URL}/shutdown/queue",
            "fetched_date": fetched_date,
            "sha256": sha256_file(cache_path),
            "license": "Публічні дані АТ «Хмельницькобленерго»",
            "records": f"{cached.get('matched_settlements', 0)}/67 н.п., "
            f"{sum(len(v) for v in out.values())} вулиць",
        }

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Referer": f"{HOE_BASE_URL}/shutdown/queue",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json",
        }
    )

    out_streets: dict[str, set[str]] = {sid: set() for sid in settlements}
    hoe_id_map: dict[str, int] = {}

    for sid, cname in canonical_names.items():
        search_names = [cname]
        if sid == "UA68040390500019596":
            search_names.append("Першотравневе")
        expected_prefix = "м." if sid == ADMIN_CENTER_ID else "с."

        matched_id: int | None = None
        for qname in search_names:
            items = _hoe_get_json(session, "/settlements", {"term": qname})
            q_low = lookup_key(qname)
            for item in items:
                text = clean_text(str(item.get("text", "")))
                if COMMUNITY_TAG.lower() not in text.lower():
                    continue
                base_part = text.split("(", 1)[0].strip().lower()
                if base_part in (q_low, f"{expected_prefix} {q_low}"):
                    matched_id = int(item["id"])
                    break
            if matched_id is not None:
                break

        if matched_id is None:
            continue
        hoe_id_map[sid] = matched_id

        # Query empty term first (returns up to 30 streets in one call for most villages)
        found: set[str] = set()
        initial = _hoe_get_json(session, f"/streets/{matched_id}", {"term": ""})
        for row in initial:
            t = clean_text(str(row.get("text", "")))
            if t:
                found.add(t)

        if len(initial) >= 30:
            # Expand over single Ukrainian letters + digits
            for ch in [*_UKR_LETTERS, *[str(d) for d in range(1, 10)]]:
                batch = _hoe_get_json(session, f"/streets/{matched_id}", {"term": ch})
                for row in batch:
                    t = clean_text(str(row.get("text", "")))
                    if t:
                        found.add(t)
                if len(batch) >= 30:
                    for sub in _UKR_SUB_CHARS:
                        sub_batch = _hoe_get_json(
                            session, f"/streets/{matched_id}", {"term": f"{ch}{sub}"}
                        )
                        for row in sub_batch:
                            t = clean_text(str(row.get("text", "")))
                            if t:
                                found.add(t)
        out_streets[sid] = found

    snapshot = {
        "matched_settlements": len(hoe_id_map),
        "hoe_id_map": hoe_id_map,
        "streets": {sid: sorted(vals) for sid, vals in out_streets.items()},
    }
    cache_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return out_streets, {
        "name": "АТ «Хмельницькобленерго» (довідник вулиць /settlements і /streets)",
        "url": f"{HOE_BASE_URL}/shutdown/queue",
        "fetched_date": datetime.now(KYIV_TZ).strftime("%Y-%m-%d"),
        "sha256": sha256_file(cache_path),
        "license": "Публічні дані АТ «Хмельницькобленерго»",
        "records": f"{len(hoe_id_map)}/67 н.п., {sum(len(v) for v in out_streets.values())} вулиць",
    }


def _load_exclusions() -> tuple[list[re.Pattern[str]], dict[str, list[re.Pattern[str]]]]:
    data = json.loads((REF_DIR / "exclusions.json").read_text(encoding="utf-8"))
    global_pats = [re.compile(p, re.IGNORECASE) for p in data["global_patterns"]]
    by_sid: dict[str, list[re.Pattern[str]]] = {}
    for item in data["by_settlement"]:
        by_sid[item["settlement_id"]] = [re.compile(p, re.IGNORECASE) for p in item["patterns"]]
    return global_pats, by_sid


def _load_rename_rules() -> dict[tuple[str | None, str], str]:
    data = json.loads((REF_DIR / "address-rules.json").read_text(encoding="utf-8"))
    rules: dict[tuple[str | None, str], str] = {}
    for rule in data["rules"]:
        if rule["type"] == "rename":
            rules[(rule.get("settlement_id"), lookup_key(rule["from"]))] = clean_text(rule["to"])
    return rules


def _is_excluded(
    sid: str,
    raw_street: str,
    global_pats: list[re.Pattern[str]],
    by_sid: dict[str, list[re.Pattern[str]]],
) -> bool:
    s = clean_text(raw_street)
    if not s:
        return True
    if any(p.search(s) for p in global_pats):
        return True
    return any(p.search(s) for p in by_sid.get(sid, []))


def _build_streets_list(
    sid: str,
    osm_raw: set[str],
    hoe_raw: set[str],
    global_pats: list[re.Pattern[str]],
    by_sid_pats: dict[str, list[re.Pattern[str]]],
    rename_rules: dict[tuple[str | None, str], str],
) -> list[dict[str, Any]]:
    merged: dict[str, StreetAccumulator] = {}

    def ingest(raw_text: str, source_tag: str) -> None:
        cleaned = clean_text(raw_text)
        if _is_excluded(sid, cleaned, global_pats, by_sid_pats):
            return

        renamed_to = rename_rules.get((sid, lookup_key(cleaned))) or rename_rules.get(
            (None, lookup_key(cleaned))
        )
        is_renamed = renamed_to is not None
        canonical_input = renamed_to if renamed_to is not None else cleaned
        stype, sname, full_name = parse_street_parts(canonical_input)
        if not sname:
            return
        key = lookup_key(full_name)

        acc = merged.get(key)
        if acc is None:
            acc = StreetAccumulator(street_type=stype, name=sname, full_name=full_name)
            merged[key] = acc

        acc.sources.add(source_tag)
        if is_renamed:
            acc.is_renamed = True
            acc.sources.add("city_council")
            acc.raw_variants.add(cleaned)
        elif cleaned.lower() != acc.full_name.lower():
            acc.raw_variants.add(cleaned)

    for s in sorted(osm_raw):
        ingest(s, "osm_polygon")
    for s in sorted(hoe_raw):
        ingest(s, "hoe_rem12")

    out: list[dict[str, Any]] = []
    for acc in sorted(merged.values(), key=lambda x: (x.full_name.lower(), x.full_name)):
        verification = "verified_renamed" if acc.is_renamed else "spatial_verified"
        out.append(
            {
                "type": acc.street_type,
                "name": acc.name,
                "full_name": acc.full_name,
                "verification": verification,
                "sources": sorted(acc.sources),
                "raw_variants": sorted(acc.raw_variants),
            }
        )
    return out


def fetch_nominatim_boundaries() -> dict[str, Any]:
    """Fetch hromada & admin-center GeoJSON polygons via Nominatim (offline check only)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / "osm_nominatim.json"
    if cache_path.exists() and cache_path.stat().st_size > 0:
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        fetched_date = datetime.fromtimestamp(cache_path.stat().st_mtime, tz=KYIV_TZ).strftime(
            "%Y-%m-%d"
        )
        return {
            "name": "OpenStreetMap Nominatim (полігон громади та адмінцентру)",
            "url": NOMINATIM_URL,
            "fetched_date": fetched_date,
            "sha256": sha256_file(cache_path),
            "license": "ODbL 1.0 (© OpenStreetMap contributors; геометрія не зберігається)",
            "records": f"{len(cached)} межові об'єкти",
        }

    results: list[dict[str, Any]] = []
    for query in (
        "Старокостянтинівська міська громада, Хмельницька область, Україна",
        "Старокостянтинів, Хмельницька область, Україна",
    ):
        resp = requests.get(
            NOMINATIM_URL,
            params={"q": query, "format": "json", "polygon_geojson": "1", "limit": "2"},
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=20,
        )
        resp.raise_for_status()
        items = resp.json()
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    results.append(
                        {
                            "query": query,
                            "osm_type": item.get("osm_type"),
                            "osm_id": item.get("osm_id"),
                            "display_name": item.get("display_name"),
                            "geojson_type": (item.get("geojson") or {}).get("type"),
                        }
                    )
        time.sleep(1.1)

    cache_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return {
        "name": "OpenStreetMap Nominatim (полігон громади та адмінцентру)",
        "url": NOMINATIM_URL,
        "fetched_date": datetime.now(KYIV_TZ).strftime("%Y-%m-%d"),
        "sha256": sha256_file(cache_path),
        "license": "ODbL 1.0 (© OpenStreetMap contributors; геометрія не зберігається)",
        "records": f"{len(results)} межові об'єкти",
    }


def write_sources_md(sources_meta: list[dict[str, Any]], *, with_overpass: bool) -> None:
    lines = [
        "# Джерела даних профілю громади (`SOURCES.md`)",
        "",
        f"> Оновлено: {datetime.now(KYIV_TZ):%Y-%m-%d} · Профіль: `UA68040390000011141` (67 н.п.)",
        "",
        (
            "Відповідно до принципу **«Важка кузня → Легкий кристал»** "
            "([`docs/03`](docs/03-community-profile.md) §4.1) та **ADR-008**:"
        ),
        (
            "- багатомегабайтні сирі дампи та геометрія OSM використовуються лише "
            "офлайн у `tools/profile_builder/`;"
        ),
        (
            "- у `data/reference/community-profile.json` зберігаються лише текстові "
            "назви, коди КАТОТТГ і статус верифікації;"
        ),
        "- жодні координати чи полігони в репозиторій не комітяться.",
        "",
        "| Джерело | URL | Дата | SHA-256 | Ліцензія | Обсяг |",
        "|---|---|---|---|---|---|",
    ]
    for src in sources_meta:
        lines.append(
            f"| {src['name']} | `{src['url']}` | {src['fetched_date']} | "
            f"`{src['sha256']}` | {src['license']} | {src['records']} |"
        )
    if not with_overpass:
        lines.extend(
            [
                "",
                "> Примітка: масовий збір вулиць через Overpass API можна запускати опційно "
                "прапорцем `--with-overpass`, а офіційний словник НАІС (Реєстр №26 "
                "`26-EX_XML_ATU.xml`) — підключати додатково при локальному оновленні довідника.",
            ]
        )
    lines.append("")
    (ROOT / "SOURCES.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")


def _check_fixture_coverage(profile_path: Path) -> None:
    if not FIXTURE_PLANNED.exists():
        return
    from src.core.community import CommunityIndex
    from src.core.normalize import AddressNormalizer

    index = CommunityIndex.from_file(profile_path)
    normalizer = AddressNormalizer.from_files(
        community_index=index,
        rules_path=REF_DIR / "address-rules.json",
        exclusions_path=REF_DIR / "exclusions.json",
    )
    doc = lxml_html.fromstring(FIXTURE_PLANNED.read_text(encoding="utf-8"))
    trs = doc.xpath("//table//tbody/tr")
    total = 0
    matched = 0
    unverified: list[tuple[str, str]] = []
    for idx, tr in enumerate(trs):
        if (tr.get("class") or "") == "street":
            continue
        raw_city = " ".join(tr.xpath(".//p[contains(@class, 'city')]")[0].itertext()).strip()
        settlement = index.match_settlement(raw_city)
        if settlement is None:
            continue
        for p in trs[idx + 1].xpath("./td/p"):
            raw_street = " ".join(p.xpath("./strong")[0].itertext()).strip()
            raw_houses = " ".join(
                p.xpath("./span[contains(@class, 'house')]")[0].itertext()
            ).strip()
            res = normalizer.normalize_address(settlement.settlement_id, raw_street, raw_houses)
            if res is None:
                continue
            total += 1
            _, addr = res
            if addr.address_status != "unverified_street":
                matched += 1
            else:
                unverified.append((settlement.display_name, raw_street))
    ratio = (matched / total) if total else 0.0
    print(f"Fixture coverage (8 Starokostiantyniv events): {matched}/{total} ({ratio:.1%})")
    if unverified:
        print(f"Unverified fixture streets: {unverified}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build community-profile.json and SOURCES.md")
    parser.add_argument(
        "--with-overpass",
        action="store_true",
        help="Also query Overpass API (IPv4) for OSM settlement polygons and streets",
    )
    parser.add_argument(
        "--skip-nominatim",
        action="store_true",
        help="Skip Nominatim boundary check",
    )
    args = parser.parse_args()

    katottg, kat_meta = fetch_katottg()

    # Map canonical village name -> settlement_id
    name_to_sid: dict[str, str] = {}
    canonical_names: dict[str, str] = {ADMIN_CENTER_ID: ADMIN_CENTER_NAME}
    for sid, info in katottg.items():
        if sid == ADMIN_CENTER_ID:
            continue
        cname = SETTLEMENT_RENAMES[sid][0] if sid in SETTLEMENT_RENAMES else info["katottg_name"]
        canonical_names[sid] = cname
        name_to_sid[cname] = sid

    sources_meta: list[dict[str, Any]] = [kat_meta]
    osm_streets: dict[str, set[str]] = {sid: set() for sid in katottg}
    if args.with_overpass:
        urllib3_conn.allowed_gai_family = lambda: socket.AF_INET
        osm_streets, osm_metas = fetch_osm_streets(katottg, canonical_names)
        sources_meta.extend(osm_metas)
    elif not args.skip_nominatim:
        sources_meta.append(fetch_nominatim_boundaries())

    hoe_streets, hoe_meta = fetch_hoe_rem12_streets(katottg, canonical_names)
    sources_meta.append(hoe_meta)

    global_pats, by_sid_pats = _load_exclusions()
    rename_rules = _load_rename_rules()

    admin_center = {
        "settlement_id": ADMIN_CENTER_ID,
        "type": "місто",
        "prefix": "м.",
        "name": ADMIN_CENTER_NAME,
        "aliases": ["старокостянтинів", "м. старокостянтинів"],
        "streets": _build_streets_list(
            ADMIN_CENTER_ID,
            osm_streets[ADMIN_CENTER_ID],
            hoe_streets[ADMIN_CENTER_ID],
            global_pats,
            by_sid_pats,
            rename_rules,
        ),
    }

    okruhy_list: list[dict[str, Any]] = []
    seen_sids: set[str] = {ADMIN_CENTER_ID}
    for okrug_id, okrug_name, village_names in OKRUHY_SPEC:
        settlement_entries: list[dict[str, Any]] = []
        for vname in sorted(village_names):
            sid = name_to_sid[vname]
            seen_sids.add(sid)
            if sid in SETTLEMENT_RENAMES:
                aliases = list(SETTLEMENT_RENAMES[sid][1])
            else:
                aliases = [vname.lower(), f"с. {vname.lower()}"]
            settlement_entries.append(
                {
                    "settlement_id": sid,
                    "type": "село",
                    "prefix": "с.",
                    "name": vname,
                    "aliases": aliases,
                    "streets": _build_streets_list(
                        sid,
                        osm_streets[sid],
                        hoe_streets[sid],
                        global_pats,
                        by_sid_pats,
                        rename_rules,
                    ),
                }
            )
        okruhy_list.append(
            {
                "okrug_id": okrug_id,
                "name": okrug_name,
                "settlements": settlement_entries,
            }
        )

    assert len(seen_sids) == 67, f"Expected 67 mapped settlements, got {len(seen_sids)}"

    profile = {
        "schema_version": "1.0",
        "updated_at": datetime.now(KYIV_TZ).strftime("%Y-%m-%d"),
        "community": {
            "community_id": COMMUNITY_ID,
            "name": "Старокостянтинівська міська територіальна громада",
            "oblast": "Хмельницька область",
            "raion": "Хмельницький район",
            "oblenergo_rem_id": 12,
            "oblenergo_community_tag": COMMUNITY_TAG,
        },
        "administrative_center": admin_center,
        "starostynski_okruhy": okruhy_list,
    }

    profile_schema = json.loads(
        (SCHEMAS_DIR / "community-profile.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(profile_schema, format_checker=FormatChecker()).validate(profile)

    REF_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REF_DIR / "community-profile.json"
    out_path.write_text(
        json.dumps(profile, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    write_sources_md(sources_meta, with_overpass=args.with_overpass)

    total_streets = len(admin_center["streets"]) + sum(
        len(s["streets"]) for ok in okruhy_list for s in ok["settlements"]
    )
    empty_settlements = [
        s["name"] for ok in okruhy_list for s in ok["settlements"] if not s["streets"]
    ]
    print(
        f"OK: built {out_path.relative_to(ROOT)} "
        f"(67 settlements, {total_streets} streets total; "
        f"city={len(admin_center['streets'])}, empty_villages={len(empty_settlements)})"
    )
    if empty_settlements:
        print(f"Villages without streets yet: {empty_settlements}")
    _check_fixture_coverage(out_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
