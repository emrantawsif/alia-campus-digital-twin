"""Campus clock: maps simulation time to local campus time (Europe/Berlin) with a time scale.

Windows' Python has no IANA time zone data by default, so the CET/CEST rule is implemented here:
summer time from the last Sunday of March 01:00 UTC to the last Sunday of October 01:00 UTC.
"""

import datetime as dt

UTC = dt.timezone.utc


def _last_sunday(year, month):
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1) if month < 12 else dt.date(year, 12, 31)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def berlin_offset_hours(utc_dt):
    """+2 in summer time, +1 otherwise (for an aware or naive-UTC datetime)."""
    y = utc_dt.year
    start = dt.datetime.combine(_last_sunday(y, 3), dt.time(1, 0))
    end = dt.datetime.combine(_last_sunday(y, 10), dt.time(1, 0))
    naive = utc_dt.replace(tzinfo=None)
    return 2 if start <= naive < end else 1


def local_to_utc(local_naive):
    """Local Berlin wall time (naive) -> naive UTC."""
    guess = local_naive - dt.timedelta(hours=1)
    off = berlin_offset_hours(guess)
    utc = local_naive - dt.timedelta(hours=off)
    if berlin_offset_hours(utc) != off:
        utc = local_naive - dt.timedelta(hours=berlin_offset_hours(utc))
    return utc


def utc_to_local(utc_naive):
    return utc_naive + dt.timedelta(hours=berlin_offset_hours(utc_naive))


class CampusClock:
    """Campus local time = start + (sim_time - t0) * scale, piecewise when the scale changes.

    ``epoch`` counts the discontinuities (a jump, live mode switched on): listeners such as the fleet's
    schedule treat a new epoch like a new day instead of catching up on everything the clock skipped."""

    def __init__(self, start_local=None, scale=30.0, sim_time=0.0):
        if start_local is None:
            start_local = dt.datetime(2026, 6, 21, 6, 30)
        self._anchor_local = start_local
        self._anchor_sim = sim_time
        self.scale = float(scale)
        self.live = False
        self.epoch = 0

    def now(self, sim_time):
        if self.live:
            return utc_to_local(dt.datetime.now(UTC).replace(tzinfo=None))
        return self._anchor_local + dt.timedelta(seconds=(sim_time - self._anchor_sim) * self.scale)

    def utc(self, sim_time):
        return local_to_utc(self.now(sim_time))

    def set_scale(self, scale, sim_time):
        self._anchor_local = self.now(sim_time)
        self._anchor_sim = sim_time
        self.scale = max(0.0, float(scale))

    def jump(self, local_dt, sim_time):
        self._anchor_local = local_dt
        self._anchor_sim = sim_time
        self.live = False
        self.epoch += 1

    def set_live(self, live, sim_time):
        if live:
            if not self.live:
                self.epoch += 1        # the clock jumps to the real time
            self.live = True
            self.scale = 1.0
        else:
            self._anchor_local = self.now(sim_time)
            self._anchor_sim = sim_time
            self.live = False

    def hour(self, sim_time):
        n = self.now(sim_time)
        return n.hour + n.minute / 60.0 + n.second / 3600.0

    def campus_seconds(self, sim_dt):
        """How many campus seconds pass in ``sim_dt`` simulation seconds."""
        return sim_dt * (1.0 if self.live else self.scale)
