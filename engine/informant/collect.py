"""Nightly collector for minute bars.

Run it once a day:

    python -m informant.collect

The first run for a symbol reaches back --backfill-days (28 by default, which
is how far Yahoo's minute history was seen to go on 25 December 2026). Later
runs start a day before the last stored bar, so a missed night is caught up
by the next run for as long as the source still holds the data.

Every run is appended to <data_dir>/runs/collector.jsonl. A run is "clean"
when no symbol failed and every required symbol returned bars.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

import pandas as pd

from . import registry
from .store import BarStore, data_dir, normalise

Fetch = Callable[[str, datetime, datetime], pd.DataFrame]

CHUNK_DAYS = 7      # the most Yahoo returns for one minute-bar request
MAX_BACKFILL = 28


def yahoo_fetch(symbol: str, start: datetime, end: datetime) -> pd.DataFrame:
    """One minute-bar request to Yahoo. Imported lazily so tests need no network."""
    import yfinance as yf

    return yf.Ticker(symbol).history(start=start, end=end, interval="1m")


@dataclass
class SymbolResult:
    symbol: str
    status: str                 # ok, no_data or error
    fetched: int = 0
    new: int = 0
    first: str | None = None
    last: str | None = None
    error: str | None = None


@dataclass
class RunResult:
    started: str
    finished: str = ""
    results: list[SymbolResult] = field(default_factory=list)
    required_missing: list[str] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(r.status == "error" for r in self.results)

    @property
    def clean(self) -> bool:
        return self.errors == 0 and not self.required_missing

    def summary(self) -> dict:
        return {
            "started": self.started,
            "finished": self.finished,
            "symbols": len(self.results),
            "ok": sum(r.status == "ok" for r in self.results),
            "no_data": sum(r.status == "no_data" for r in self.results),
            "errors": self.errors,
            "new_bars": sum(r.new for r in self.results),
            "required_missing": self.required_missing,
            "clean": self.clean,
        }


def _windows(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    out, cursor = [], start
    while cursor < end:
        stop = min(cursor + timedelta(days=CHUNK_DAYS), end)
        out.append((cursor, stop))
        cursor = stop
    return out


def collect_symbol(symbol: str, store: BarStore, fetch: Fetch, now: datetime,
                   backfill_days: int, pause: float) -> SymbolResult:
    backfill_days = max(1, min(backfill_days, MAX_BACKFILL))
    earliest = now - timedelta(days=backfill_days)
    last = store.last_timestamp(symbol)
    start = max(earliest, last.to_pydatetime() - timedelta(days=1)) if last is not None else earliest
    parts, error = [], None
    for lo, hi in _windows(start, now):
        try:
            frame = fetch(symbol, lo, hi)
            if frame is not None and not frame.empty:
                parts.append(normalise(frame))
        except Exception as exc:  # one bad window must not stop the run
            error = f"{type(exc).__name__}: {exc}"[:300]
        if pause:
            time.sleep(pause)
    if not parts:
        return SymbolResult(symbol, "error" if error else "no_data", error=error)
    bars = pd.concat(parts)
    bars = bars[~bars.index.duplicated(keep="last")].sort_index()
    new = store.write(symbol, bars)
    return SymbolResult(symbol, "error" if error else "ok", fetched=len(bars), new=new,
                        first=bars.index[0].isoformat(), last=bars.index[-1].isoformat(), error=error)


def run(symbols: list[str], store: BarStore | None = None, fetch: Fetch = yahoo_fetch,
        now: datetime | None = None, backfill_days: int = MAX_BACKFILL, pause: float = 0.4,
        required: set[str] | None = None, log: bool = True) -> RunResult:
    store = store or BarStore()
    now = now or datetime.now(timezone.utc)
    result = RunResult(started=now.isoformat())
    for symbol in symbols:
        result.results.append(collect_symbol(symbol, store, fetch, now, backfill_days, pause))
    got = {r.symbol for r in result.results if r.fetched}
    result.required_missing = sorted((required or set()) - got)
    result.finished = datetime.now(timezone.utc).isoformat()
    if log:
        append_log(store.root, result)
    return result


def log_path(root: Path | str) -> Path:
    return Path(root) / "runs" / "collector.jsonl"


def append_log(root: Path, result: RunResult) -> None:
    path = log_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {**result.summary(), "results": [asdict(r) for r in result.results]}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def recent_runs(root: Path, count: int = 7) -> list[dict]:
    path = log_path(root)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines[-count:]]


def required_symbols(products: list[registry.Product]) -> set[str]:
    """Symbols that must return bars for a run to count as clean.

    Lines marked on_request can go a week without a single trade, so only the
    proactive lines, the futures and the unleveraged underlyings are required.
    """
    return {p.yahoo for p in products
            if p.cards == "proactive" or p.category in ("future", "underlying")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect minute bars for the tracked products.")
    parser.add_argument("--backfill-days", type=int, default=MAX_BACKFILL)
    parser.add_argument("--symbols", nargs="*", help="Yahoo symbols; default is the whole registry")
    parser.add_argument("--report", action="store_true", help="show the last seven runs and exit")
    args = parser.parse_args(argv)

    root = data_dir()
    if args.report:
        runs = recent_runs(root)
        for r in runs:
            flag = "clean" if r["clean"] else "NOT CLEAN"
            print(f"{r['started'][:16]}  {flag:9}  ok={r['ok']:3} no_data={r['no_data']:2} "
                  f"errors={r['errors']:2} new_bars={r['new_bars']}")
        print(f"{sum(r['clean'] for r in runs)} of the last {len(runs)} runs were clean")
        return 0

    products = registry.load()
    symbols = args.symbols or registry.yahoo_symbols(products)
    required = required_symbols(products) & set(symbols)
    result = run(symbols, BarStore(root), backfill_days=args.backfill_days, required=required)
    for r in result.results:
        if r.status != "ok":
            print(f"{r.symbol:10} {r.status} {r.error or ''}")
    print(json.dumps(result.summary(), indent=2))
    return 0 if result.clean else 1


if __name__ == "__main__":
    sys.exit(main())
