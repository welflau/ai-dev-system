from datetime import datetime, timedelta, timezone

import pytest

from time_utils import elapsed_seconds, minutes_since, parse_time, utc_now, wall_now
from utils import now_iso


def test_local_database_strings_and_explicit_protocol_offsets_are_preserved():
    assert parse_time(now_iso()).tzinfo is None and wall_now().tzinfo is None
    assert utc_now().utcoffset() == timedelta(0)
    assert wall_now(timezone(timedelta(hours=8))).utcoffset() == timedelta(hours=8)
    assert minutes_since("不是时间") == -1


@pytest.mark.parametrize("stamp", ["2026-11-27T12:00:00", "2026-11-27T04:00:00Z",
                                  "2026-11-26T23:00:00-05:00", "2026-11-27T12:00:00+08:00"])
def test_local_history_z_and_nonlocal_offsets_measure_same_five_minutes(stamp):
    now = datetime.fromisoformat("2026-11-27T12:05:00+08:00")
    assert elapsed_seconds(stamp, now=now) == 300
