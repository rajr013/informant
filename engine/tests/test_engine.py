from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from informant import collect, import_csv, models, registry
from informant.store import BarStore, normalise

NOW = datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)


def bars(start, minutes, tz="Europe/London", price=2.0):
    index = pd.date_range(start, periods=minutes, freq="1min", tz=tz)
    return pd.DataFrame({"Open": price, "High": price + 0.01, "Low": price - 0.01,
                         "Close": price, "Volume": 100}, index=index)


# ---- registry -------------------------------------------------------------

def test_registry_loads_and_has_no_duplicates():
    products = registry.load()
    symbols = [p.yahoo for p in products]
    assert len(symbols) == len(set(symbols))
    assert {"3SIL.L", "AGQ", "CLH27.NYM", "SNV3.L"} <= set(symbols)


def test_dropped_tickers_are_absent():
    symbols = {p.symbol for p in registry.load()}
    assert not {"SPL3", "SNK", "3SAA", "3SAP"} & symbols


def test_short_lines_have_negative_leverage():
    by_symbol = {p.symbol: p for p in registry.load()}
    assert by_symbol["3GOS"].leverage == -3 and by_symbol["3GOS"].direction == "short"
    assert by_symbol["QS5L"].leverage == 5 and by_symbol["QS5L"].direction == "long"


def test_near_dormant_lines_are_on_request():
    by_symbol = {p.symbol: p for p in registry.load()}
    for symbol in ("3M7S", "3MG7", "3LAP", "3LAL", "3SAL", "5USL", "3HCS"):
        assert by_symbol[symbol].cards == "on_request"
    assert by_symbol["3SIL"].cards == "proactive"


def test_registry_rejects_bad_rows(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("products:\n  - {symbol: X, yahoo: X, venue: MARS, category: index,"
                   " underlying: x, leverage: 3, cards: proactive}\n")
    with pytest.raises(ValueError):
        registry.load(bad)


# ---- store ----------------------------------------------------------------

def test_store_converts_to_utc_and_round_trips(tmp_path):
    store = BarStore(tmp_path)
    added = store.write("3SIL.L", bars("2026-12-23 08:00", 5))
    out = store.read("3SIL.L")
    assert added == 5 and len(out) == 5
    assert str(out.index.tz) == "UTC"
    assert out.index[0] == pd.Timestamp("2026-12-23 08:00", tz="UTC")   # London is on UTC in December
    assert list(out.columns) == ["open", "high", "low", "close", "volume"]


def test_store_is_idempotent_and_merges_overlap(tmp_path):
    store = BarStore(tmp_path)
    store.write("AGQ", bars("2026-12-23 09:30", 10, tz="America/New_York"))
    assert store.write("AGQ", bars("2026-12-23 09:30", 10, tz="America/New_York")) == 0
    assert store.write("AGQ", bars("2026-12-23 09:35", 10, tz="America/New_York")) == 5
    assert len(store.read("AGQ")) == 15


def test_store_splits_days_on_utc(tmp_path):
    store = BarStore(tmp_path)
    store.write("GC=F", bars("2026-12-22 18:58", 4, tz="America/New_York"))   # 23:58 UTC onward
    files = sorted(p.name for p in (tmp_path / "bars" / "1m" / "GC=F").iterdir())
    assert files == ["2026-12-22.parquet", "2026-12-23.parquet"]
    assert store.last_timestamp("GC=F") == pd.Timestamp("2026-12-23 00:01", tz="UTC")


def test_store_refuses_naive_timestamps():
    frame = bars("2026-12-23 08:00", 2).tz_localize(None)
    with pytest.raises(ValueError):
        normalise(frame)


# ---- collector ------------------------------------------------------------

class FakeYahoo:
    """Returns one bar an hour inside the window asked for, and records the calls."""

    def __init__(self, empty=(), broken=()):
        self.calls, self.empty, self.broken = [], set(empty), set(broken)

    def __call__(self, symbol, start, end):
        self.calls.append((symbol, start, end))
        if symbol in self.broken:
            raise RuntimeError("Too Many Requests")
        if symbol in self.empty:
            return pd.DataFrame()
        index = pd.date_range(start, end, freq="1h", tz="UTC", inclusive="left")
        return pd.DataFrame({"Open": 1.0, "High": 1.0, "Low": 1.0, "Close": 1.0, "Volume": 1}, index=index)


def test_first_run_backfills_in_seven_day_windows(tmp_path):
    fake = FakeYahoo()
    result = collect.run(["3SIL.L"], BarStore(tmp_path), fake, now=NOW, pause=0)
    assert len(fake.calls) == 4                                   # 28 days in four requests
    assert fake.calls[0][1] == NOW - timedelta(days=28)
    assert all(hi - lo <= timedelta(days=7) for _, lo, hi in fake.calls)
    assert result.results[0].status == "ok" and result.results[0].new == 28 * 24


def test_second_run_only_fetches_from_the_last_bar(tmp_path):
    store, fake = BarStore(tmp_path), FakeYahoo()
    collect.run(["3SIL.L"], store, fake, now=NOW, pause=0)
    fake.calls.clear()
    later = NOW + timedelta(days=1)
    result = collect.run(["3SIL.L"], store, fake, now=later, pause=0)
    assert len(fake.calls) == 1
    assert fake.calls[0][1] == NOW - timedelta(hours=1) - timedelta(days=1)   # a day before the last bar
    assert result.results[0].new == 24                            # only the new day is added


def test_one_failing_symbol_does_not_stop_the_run(tmp_path):
    fake = FakeYahoo(broken={"AGQ"})
    result = collect.run(["AGQ", "UCO"], BarStore(tmp_path), fake, now=NOW, pause=0,
                         required={"AGQ", "UCO"})
    by = {r.symbol: r for r in result.results}
    assert by["AGQ"].status == "error" and "Too Many Requests" in by["AGQ"].error
    assert by["UCO"].status == "ok"
    assert not result.clean and result.required_missing == ["AGQ"]


def test_run_is_clean_when_only_optional_lines_are_silent(tmp_path):
    fake = FakeYahoo(empty={"3M7S.L"})
    result = collect.run(["3SIL.L", "3M7S.L"], BarStore(tmp_path), fake, now=NOW, pause=0,
                         required={"3SIL.L"})
    assert result.clean and result.summary()["no_data"] == 1


def test_runs_are_logged_and_reported(tmp_path):
    store = BarStore(tmp_path)
    for day in range(3):
        collect.run(["3SIL.L"], store, FakeYahoo(), now=NOW + timedelta(days=day), pause=0,
                    required={"3SIL.L"})
    runs = collect.recent_runs(tmp_path)
    assert len(runs) == 3 and all(r["clean"] for r in runs)
    assert runs[0]["results"][0]["symbol"] == "3SIL.L"


def test_required_symbols_skip_on_request_lines():
    required = collect.required_symbols(registry.load())
    assert "3SIL.L" in required and "CLH27.NYM" in required and "GLD" in required
    assert "3M7S.L" not in required


# ---- backfill import ------------------------------------------------------

def test_backfill_csv_imports_once(tmp_path):
    folder = tmp_path / "drive"
    folder.mkdir()
    frame = bars("2026-12-23 08:00", 6)
    frame["Dividends"] = 0.0
    frame.to_csv(folder / "3SIL.L_1m_to_20261225.csv")
    store = BarStore(tmp_path / "data")
    assert import_csv.import_folder(folder, store) == {"3SIL.L": 6}
    assert import_csv.import_folder(folder, store) == {"3SIL.L": 0}
    assert store.read("3SIL.L").index[0] == pd.Timestamp("2026-12-23 08:00", tz="UTC")


# ---- journal data model ---------------------------------------------------

def test_journal_chain_links_and_keeps_utc():
    engine = create_engine("sqlite://")
    models.create_all(engine)
    dubai = timezone(timedelta(hours=4))
    with Session(engine) as session:
        card = models.Card(underlying="gold", symbol="3GOL", category="commodity", setup="trend_pullback",
                           grade="unproven", verdict="long", why_now="example",
                           plan={"in": [50, 40, 10], "out": [50, 30, 20], "stop": 22.60},
                           both_sides={"long": 0.2, "short": -0.4})
        position = models.Position(card=card, symbol="3GOL")
        position.fills.append(models.Fill(side="buy", price=23.50, shares=100, source="text",
                                          at=datetime(2026, 12, 23, 13, 0, tzinfo=dubai)))
        prompt = models.Prompt(kind="carry_check", card=card, position=position,
                               reason={"shuts_in_minutes": 30})
        prompt.replies.append(models.Reply(channel="telegram", action="followed"))
        headline = models.Headline(source="Example Wire", title="Example headline",
                                   url="https://example.com/a", event_tag="cpi", underlyings=["gold"])
        headline.shown.append(models.HeadlineShown())
        session.add_all([card, headline])
        session.flush()
        headline.shown[0].card_id = card.id
        session.add(models.Outcome(position_id=position.id, pnl_money=310.0, pnl_pct=13.2, currency="USD"))
        session.commit()

        stored = session.get(models.Card, card.id)
        fill = stored.positions[0].fills[0]
        assert fill.at == datetime(2026, 12, 23, 9, 0, tzinfo=timezone.utc)     # 13:00 Dubai
        assert fill.at.tzinfo is not None
        assert stored.prompts[0].replies[0].action == "followed"
        assert session.get(models.Headline, headline.id).shown[0].card_id == card.id


def test_journal_refuses_naive_timestamps():
    engine = create_engine("sqlite://")
    models.create_all(engine)
    with Session(engine) as session:
        session.add(models.Event(tag="eia", name="EIA weekly", scheduled_at=datetime(2026, 12, 30, 15, 30)))
        with pytest.raises(Exception):
            session.commit()
