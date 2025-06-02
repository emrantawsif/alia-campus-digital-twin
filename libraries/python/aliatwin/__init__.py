"""aliatwin: shared runtime library of the ALIA Campus Digital Twin.

Every Webots controller of this project (twin_core, fleet_manager, alia_bot, elevator, life)
and the world generator import this package. It holds the parts that must agree between them:
the campus model (rooms, floors, navigation graph), the radio protocol, geometry helpers, the
campus clock, the solar model and the weather model.

Controllers add ``<project>/libraries/python`` to ``sys.path`` before importing it::

    import os, sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'libraries', 'python'))
    from aliatwin import campus
"""

import os

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..'))
DATA_DIR = os.path.join(PROJECT_ROOT, 'data')
CAMPUS_JSON = os.path.join(DATA_DIR, 'campus.json')

__all__ = ['PROJECT_ROOT', 'DATA_DIR', 'CAMPUS_JSON']
