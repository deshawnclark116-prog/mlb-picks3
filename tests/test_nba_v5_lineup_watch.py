import datetime as dt
import unittest

from nba.nba_v5_lineup_watch import check_times

NOW = dt.datetime(2026, 12, 1, 23, 0, tzinfo=dt.timezone.utc)


def g(tip):
    return {"game_id": tip, "tipoff_utc": tip}


class WatchTests(unittest.TestCase):
    def test_first_check_is_28_minutes_before_tip_with_retries(self):
        times = check_times([g("2026-12-02T00:00:00+00:00")], NOW)
        self.assertEqual([t.strftime("%H:%M") for t in times], ["23:32", "23:42", "23:52"])

    def test_games_with_same_tip_share_checks(self):
        times = check_times([g("2026-12-02T00:00:00+00:00"), g("2026-12-02T00:00:00Z")], NOW)
        self.assertEqual(len(times), 3)

    def test_past_checks_and_started_games_are_skipped(self):
        late = dt.datetime(2026, 12, 1, 23, 40, tzinfo=dt.timezone.utc)
        times = check_times([g("2026-12-02T00:00:00+00:00")], late)
        self.assertEqual([t.strftime("%H:%M") for t in times], ["23:42", "23:52"])
        self.assertEqual(check_times([g("2026-12-01T22:00:00+00:00")], NOW), [])

    def test_later_games_get_their_own_times(self):
        times = check_times([g("2026-12-02T00:00:00+00:00"), g("2026-12-02T03:00:00+00:00")], NOW)
        self.assertEqual(times[3].strftime("%H:%M"), "02:32")


if __name__ == "__main__":
    unittest.main()
