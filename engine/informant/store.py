"""Minute-bar store.

One Parquet file per symbol per UTC day:

    <data_dir>/bars/1m/<symbol>/<YYYY-MM-DD>.parquet

Writes merge with what is already on disk and are safe to repeat: saving the
same bars twice leaves one copy. Every timestamp is stored in UTC.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]


def data_dir() -> Path:
    return Path(os.environ.get("INFORMANT_DATA_DIR", "data"))


def _safe(symbol: str) -> str:
    """A folder name for a symbol. '=' and '.' are kept; anything else odd becomes '_'."""
    return re.sub(r"[^A-Za-z0-9=._-]", "_", symbol)


def normalise(frame: pd.DataFrame) -> pd.DataFrame:
    """Lower-case the columns, keep the five we store, and index by UTC time."""
    if frame is None or frame.empty:
        return pd.DataFrame(columns=COLUMNS, index=pd.DatetimeIndex([], tz="UTC", name="ts"))
    out = frame.rename(columns=str.lower)
    missing = [c for c in COLUMNS if c not in out.columns]
    if missing:
        raise ValueError(f"bars are missing columns: {missing}")
    out = out[COLUMNS].copy()
    index = pd.DatetimeIndex(out.index)
    if index.tz is None:
        raise ValueError("bar timestamps must carry a time zone")
    out.index = index.tz_convert("UTC").rename("ts")
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out.dropna(subset=["close"])


class BarStore:
    def __init__(self, root: Path | str | None = None, interval: str = "1m"):
        self.root = Path(root) if root is not None else data_dir()
        self.interval = interval

    def _folder(self, symbol: str) -> Path:
        return self.root / "bars" / self.interval / _safe(symbol)

    def write(self, symbol: str, frame: pd.DataFrame) -> int:
        """Merge bars into the store. Returns how many bars were new."""
        bars = normalise(frame)
        if bars.empty:
            return 0
        folder = self._folder(symbol)
        folder.mkdir(parents=True, exist_ok=True)
        added = 0
        for day, chunk in bars.groupby(bars.index.date):
            path = folder / f"{day.isoformat()}.parquet"
            if path.exists():
                existing = pd.read_parquet(path)
                merged = pd.concat([existing, chunk])
                merged = merged[~merged.index.duplicated(keep="last")].sort_index()
                added += len(merged) - len(existing)
            else:
                merged = chunk
                added += len(chunk)
            tmp = path.with_suffix(".parquet.tmp")
            merged.to_parquet(tmp)
            tmp.replace(path)  # atomic, so a crash never leaves half a file
        return added

    def read(self, symbol: str, start: str | None = None, end: str | None = None) -> pd.DataFrame:
        """All stored bars for a symbol, optionally between two UTC dates (inclusive)."""
        folder = self._folder(symbol)
        if not folder.exists():
            return normalise(pd.DataFrame())
        files = sorted(folder.glob("*.parquet"))
        if start:
            files = [f for f in files if f.stem >= start]
        if end:
            files = [f for f in files if f.stem <= end]
        if not files:
            return normalise(pd.DataFrame())
        return pd.concat(pd.read_parquet(f) for f in files).sort_index()

    def last_timestamp(self, symbol: str) -> pd.Timestamp | None:
        folder = self._folder(symbol)
        files = sorted(folder.glob("*.parquet")) if folder.exists() else []
        if not files:
            return None
        return pd.read_parquet(files[-1]).index.max()

    def symbols(self) -> list[str]:
        base = self.root / "bars" / self.interval
        return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.exists() else []
