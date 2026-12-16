"""Source adapters for external street verification."""

from __future__ import annotations

from tools.street_verifier.adapters.kadastrovakarta import parse_kadastrovakarta_html
from tools.street_verifier.adapters.osm_local import load_osm_local_streets
from tools.street_verifier.adapters.postcode_in_ua import parse_postcode_in_ua_html

__all__ = [
    "load_osm_local_streets",
    "parse_kadastrovakarta_html",
    "parse_postcode_in_ua_html",
]
