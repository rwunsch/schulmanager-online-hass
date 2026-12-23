"""Schools can set other times for single weekdays."""
import unittest

# Period times moved to the library unchanged; these tests now run against it.
from aioschulmanager.parsing import periods as utils

SUNDAY, MONDAY, FRIDAY = "2030-01-06", "2030-01-07", "2030-01-11"


class WeekdayTimesTests(unittest.TestCase):
    grid = [{"number": "1", "from": "08:00:00", "until": "08:45:00",
             "fromByDay": ["07:00:00", None, None, None, None, "09:00:00", None],
             "untilByDay": [None, None, None, None, None, "09:30:00", None]}]

    def test_only_the_named_weekday_changes(self):
        times = lambda day: utils.find_period_times(self.grid, 1, day)
        self.assertEqual(times(MONDAY), ("08:00:00", "08:45:00"))
        self.assertEqual(times(FRIDAY), ("09:00:00", "09:30:00"))
        self.assertEqual(times(SUNDAY), ("07:00:00", "08:45:00"))

    def test_missing_or_odd_values_keep_the_normal_time(self):
        for by_day in (None, [], {}, "x", [1, 2, 3, 4, 5, 6, 7]):
            grid = [{**self.grid[0], "fromByDay": by_day, "untilByDay": by_day}]
            self.assertEqual(utils.find_period_times(grid, 1, FRIDAY), ("08:00:00", "08:45:00"))
        self.assertEqual(utils.find_period_times(self.grid, 1, None), ("08:00:00", "08:45:00"))


if __name__ == "__main__":
    unittest.main()
