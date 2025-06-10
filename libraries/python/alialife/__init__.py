"""alialife: animation building blocks for the people, animals and vehicles of the ALIA twin.

Copied from the tested spike (Webots R2025a, Python 3.11, standard library only) and used by the
``life`` supervisor (controllers/life):

* ``kin``       angle helpers, rotations, arc-length paths, FastSetter (ctypes field writes)
* ``humans``    central-supervisor animation of stock Pedestrian PROTOs (13 hidden joint fields):
                gaits, sit, stand up, idle, wave, fall/lie/get-up choreography, props (rollator)
* ``animals``   graze / wander / follow behaviour of the static animal PROTOs (Sheep, Dog, ...)
* ``vehicles``  *Simple vehicle PROTOs moved along paths, wheel spin through the hidden fields

Costs measured in the spike: ~24-62 us per field write inside Webots (grows with the world), so
budget the writes (change thresholds, level of detail by distance to the Viewpoint).
"""
