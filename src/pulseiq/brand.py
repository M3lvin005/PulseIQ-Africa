"""Approved PulseIQ evidence-aperture identity assets."""

from pathlib import Path

BRAND_ASSETS = Path(__file__).resolve().parent / "assets" / "brand"
BRAND_ICON = BRAND_ASSETS / "favicon.png"
BRAND_SYMBOL = (BRAND_ASSETS / "symbol-white.svg").read_text(encoding="utf-8")
