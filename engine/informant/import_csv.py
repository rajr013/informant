"""Load the Colab backfill files into the bar store.

The backfill of 25 December 2026 saved one CSV per symbol to Google Drive,
named like 3SIL.L_1m_to_20261225.csv. Download that folder and run:

    python -m informant.import_csv <folder>

Loading the same files twice is harmless.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from .store import BarStore


def symbol_from_name(path: Path) -> str:
    return path.name.split("_1m_to_")[0]


def read_backfill(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path, index_col=0)
    frame.index = pd.to_datetime(frame.index, utc=True)
    return frame


def import_folder(folder: Path | str, store: BarStore | None = None) -> dict[str, int]:
    store = store or BarStore()
    added: dict[str, int] = {}
    for path in sorted(Path(folder).glob("*_1m_to_*.csv")):
        symbol = symbol_from_name(path)
        added[symbol] = added.get(symbol, 0) + store.write(symbol, read_backfill(path))
    return added


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print(__doc__)
        return 2
    added = import_folder(args[0])
    for symbol, count in added.items():
        print(f"{symbol:10} new bars={count}")
    print(f"{len(added)} symbols, {sum(added.values())} new bars")
    return 0


if __name__ == "__main__":
    sys.exit(main())
