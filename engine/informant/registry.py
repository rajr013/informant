"""The tracked-product registry, loaded from tracked.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

VENUES = {"LSE", "US", "FUT"}
CATEGORIES = {"commodity", "commodity_shares", "index", "single_stock", "future", "underlying"}
CARD_MODES = {"proactive", "on_request"}

DEFAULT_PATH = Path(__file__).with_name("tracked.yaml")


@dataclass(frozen=True)
class Product:
    symbol: str
    yahoo: str
    venue: str
    category: str
    underlying: str
    leverage: int
    cards: str

    @property
    def direction(self) -> str:
        return "long" if self.leverage > 0 else "short"


def load(path: Path | str = DEFAULT_PATH) -> list[Product]:
    """Read the registry and refuse anything malformed or duplicated."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    products = [Product(**row) for row in raw["products"]]
    seen: set[str] = set()
    for p in products:
        if p.venue not in VENUES:
            raise ValueError(f"{p.symbol}: unknown venue {p.venue!r}")
        if p.category not in CATEGORIES:
            raise ValueError(f"{p.symbol}: unknown category {p.category!r}")
        if p.cards not in CARD_MODES:
            raise ValueError(f"{p.symbol}: unknown cards mode {p.cards!r}")
        if p.leverage == 0 or abs(p.leverage) > 5:
            raise ValueError(f"{p.symbol}: leverage {p.leverage} is outside -5 to 5")
        if p.yahoo in seen:
            raise ValueError(f"{p.yahoo} is listed twice")
        seen.add(p.yahoo)
    return products


def yahoo_symbols(products: list[Product] | None = None) -> list[str]:
    return [p.yahoo for p in (products if products is not None else load())]
