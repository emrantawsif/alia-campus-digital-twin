"""Building physics plausibility over simulated days (no Webots needed)."""

import datetime as dt
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))

from aliatwin import building, campus, clock, weather  # noqa: E402


def run_day(date, mode='story', step_min=2):
    c = campus.load()
    b = building.BuildingModel(c)
    w = weather.WeatherEngine(c.geo['lat'], c.geo['lon'], mode=mode)
    t = dt.datetime(date.year, date.month, date.day, 0, 0)
    log = []
    for k in range(int(24 * 60 / step_min)):
        loc = t + dt.timedelta(minutes=k * step_min)
        snap = w.update(loc, clock.local_to_utc(loc), step_min * 60)
        b.step(step_min * 60, loc.hour + loc.minute / 60.0, snap, {}, robots_charging_kw=1.2, elevators_kw=0.8)
        log.append((loc, dict(snap), dict(b.energy), b.summary(), {rid: r.temp for rid, r in b.rooms.items()},
                    {rid: r.co2 for rid, r in b.rooms.items()}))
    return b, log


class BuildingTest(unittest.TestCase):
    def test_summer_day(self):
        b, log = run_day(dt.date(2026, 6, 21))
        temps = [t for row in log for t in row[4].values()]
        co2 = [v for row in log for v in row[5].values()]
        self.assertGreater(min(temps), 15.0)
        self.assertLess(max(temps), 34.0)
        self.assertLess(max(co2), 2600)
        pv = [(row[0].hour, row[2]['pv_kw']) for row in log]
        peak_hour = max(pv, key=lambda p: p[1])[0]
        self.assertTrue(9 <= peak_hour <= 15, peak_hour)
        self.assertGreater(b.today['pv_kwh'], 300)

    def test_winter_day_heats(self):
        b, log = run_day(dt.date(2026, 1, 15))
        temps = [log[-1][4][rid] for rid, r in b.rooms.items() if r.kind == 'care']
        self.assertGreater(min(temps), 18.0)
        self.assertGreater(b.today['heat_kwh'], 500)


if __name__ == '__main__':
    unittest.main()
