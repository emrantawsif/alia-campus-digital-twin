"""Opt-in profiling of a controller (``ALIA_PROFILE=1``).

``run_profiled(name, func)`` runs ``func()`` under cProfile when the environment variable is set and
writes ``data/logs/profile_<name>.txt`` (top functions by own time and by cumulative time) when it
returns or raises. Time spent inside ``step`` is the controller waiting for Webots and the other
controllers, so the report also tells which side of the synchronisation is the slow one.
"""

import io
import os
import time

from . import PROJECT_ROOT


def run_profiled(name, func):
    if not os.environ.get('ALIA_PROFILE'):
        return func()
    import cProfile
    import pstats
    prof = cProfile.Profile()
    wall0 = time.perf_counter()
    prof.enable()
    try:
        return func()
    finally:
        prof.disable()
        wall = time.perf_counter() - wall0
        out = io.StringIO()
        out.write('profile of %s: %.1f s wall\n\n' % (name, wall))
        stats = pstats.Stats(prof, stream=out)
        stats.sort_stats('tottime').print_stats(30)
        stats.sort_stats('cumulative').print_stats(30)
        log_dir = os.path.join(PROJECT_ROOT, 'data', 'logs')
        os.makedirs(log_dir, exist_ok=True)
        safe = ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in name)
        with open(os.path.join(log_dir, 'profile_%s.txt' % safe), 'w', encoding='utf-8') as fh:
            fh.write(out.getvalue())
