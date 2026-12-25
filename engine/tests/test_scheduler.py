from datetime import datetime, timedelta, timezone

from informant import collect, scheduler
from informant.store import BarStore

RUN_AT = scheduler.parse_run_at("22:30")


def at(hour, minute=0, day=24):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


def test_next_run_is_later_today_before_the_run_time():
    assert scheduler.next_run(at(9), RUN_AT) == at(22, 30)


def test_next_run_rolls_to_tomorrow_at_or_after_the_run_time():
    assert scheduler.next_run(at(22, 30), RUN_AT) == at(22, 30, day=25)
    assert scheduler.next_run(at(23, 59), RUN_AT) == at(22, 30, day=25)


def test_due_when_never_run_or_stale_but_not_when_recent():
    assert scheduler.is_due(None, at(9))
    assert scheduler.is_due(at(9) - timedelta(hours=21), at(9))
    assert not scheduler.is_due(at(9) - timedelta(hours=2), at(9))


def test_last_started_reads_the_run_log(tmp_path):
    assert scheduler.last_started(tmp_path) is None
    result = collect.run([], BarStore(tmp_path), now=at(22, 30), pause=0)
    assert scheduler.last_started(tmp_path) == at(22, 30)
    assert result.clean


def test_run_once_survives_a_failing_collector(monkeypatch, capsys):
    def boom(argv):
        raise RuntimeError("feed down")
    monkeypatch.setattr(collect, "main", boom)
    scheduler.run_once()                       # must not raise
    assert "feed down" in capsys.readouterr().err
