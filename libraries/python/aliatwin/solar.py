"""Sun and moon positions (NOAA solar calculator equations; low-precision lunar model).

All functions take naive UTC datetimes. Angles out are degrees; azimuth is measured clockwise
from north (0 = N, 90 = E). ``sun_vector_enu`` turns that into an ENU unit vector (x east, y north,
z up) pointing from the ground towards the sun.
"""

import datetime as dt
import math


def _julian_day(utc):
    y, m = utc.year, utc.month
    d = utc.day + (utc.hour + (utc.minute + (utc.second + utc.microsecond / 1e6) / 60.0) / 60.0) / 24.0
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + a // 4
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + d + b - 1524.5


def sun_position(utc, lat, lon):
    """Return dict(azimuth, elevation, declination, eq_time_min, refraction-corrected elevation)."""
    jd = _julian_day(utc)
    t = (jd - 2451545.0) / 36525.0
    l0 = (280.46646 + t * (36000.76983 + 0.0003032 * t)) % 360.0
    m = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    e = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    mr = math.radians(m)
    c = (math.sin(mr) * (1.914602 - t * (0.004817 + 0.000014 * t)) + math.sin(2 * mr) * (0.019993 - 0.000101 * t)
         + math.sin(3 * mr) * 0.000289)
    true_long = l0 + c
    omega = 125.04 - 1934.136 * t
    app_long = true_long - 0.00569 - 0.00478 * math.sin(math.radians(omega))
    eps0 = 23.0 + (26.0 + (21.448 - t * (46.815 + t * (0.00059 - t * 0.001813))) / 60.0) / 60.0
    eps = eps0 + 0.00256 * math.cos(math.radians(omega))
    decl = math.degrees(math.asin(math.sin(math.radians(eps)) * math.sin(math.radians(app_long))))
    y = math.tan(math.radians(eps / 2)) ** 2
    l0r = math.radians(l0)
    eq_time = 4 * math.degrees(y * math.sin(2 * l0r) - 2 * e * math.sin(mr) + 4 * e * y * math.sin(mr) * math.cos(2 * l0r)
                               - 0.5 * y * y * math.sin(4 * l0r) - 1.25 * e * e * math.sin(2 * mr))
    minutes = utc.hour * 60 + utc.minute + (utc.second + utc.microsecond / 1e6) / 60.0
    tst = (minutes + eq_time + 4 * lon) % 1440.0
    ha = tst / 4.0 - 180.0 if tst / 4.0 >= 0 else tst / 4.0 + 180.0
    latr, declr, har = math.radians(lat), math.radians(decl), math.radians(ha)
    cos_zen = math.sin(latr) * math.sin(declr) + math.cos(latr) * math.cos(declr) * math.cos(har)
    cos_zen = max(-1.0, min(1.0, cos_zen))
    zen = math.degrees(math.acos(cos_zen))
    elev = 90.0 - zen
    # atmospheric refraction
    if elev > 85:
        refr = 0.0
    else:
        te = math.tan(math.radians(elev))
        if elev > 5:
            refr = 58.1 / te - 0.07 / te ** 3 + 0.000086 / te ** 5
        elif elev > -0.575:
            refr = 1735 + elev * (-518.2 + elev * (103.4 + elev * (-12.79 + elev * 0.711)))
        else:
            refr = -20.774 / te
        refr /= 3600.0
    elev_c = elev + refr
    az_den = math.cos(latr) * math.sin(math.radians(zen))
    if abs(az_den) > 1e-9:
        cos_az = ((math.sin(latr) * cos_zen) - math.sin(declr)) / az_den
        cos_az = max(-1.0, min(1.0, cos_az))
        az = math.degrees(math.acos(cos_az))
        az = (az + 180.0) % 360.0 if ha > 0 else (540.0 - az) % 360.0
    else:
        az = 180.0 if lat > 0 else 0.0
    return dict(azimuth=az, elevation=elev_c, elevation_geometric=elev, declination=decl, eq_time_min=eq_time)


def sun_times(date, lat, lon):
    """Sunrise, solar noon and sunset (naive UTC datetimes) for a calendar date (zenith 90.833)."""
    noon_guess = dt.datetime(date.year, date.month, date.day, 12, 0)
    p = sun_position(noon_guess, lat, lon)
    solar_noon_min = 720 - 4 * lon - p['eq_time_min']
    decl = math.radians(p['declination'])
    latr = math.radians(lat)
    cos_ha = (math.cos(math.radians(90.833)) / (math.cos(latr) * math.cos(decl)) - math.tan(latr) * math.tan(decl))
    base = dt.datetime(date.year, date.month, date.day)
    noon = base + dt.timedelta(minutes=solar_noon_min)
    if cos_ha > 1:      # polar night
        return None, noon, None
    if cos_ha < -1:     # midnight sun
        return None, noon, None
    ha = math.degrees(math.acos(cos_ha))
    return (base + dt.timedelta(minutes=solar_noon_min - 4 * ha), noon,
            base + dt.timedelta(minutes=solar_noon_min + 4 * ha))


def sun_vector_enu(azimuth_deg, elevation_deg):
    az, el = math.radians(azimuth_deg), math.radians(elevation_deg)
    return (math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el))


def moon_position(utc, lat, lon):
    """Low-precision moon (about 1 degree): azimuth, elevation, illuminated fraction, phase angle."""
    d = _julian_day(utc) - 2451545.0
    L = math.radians((218.316 + 13.176396 * d) % 360)
    M = math.radians((134.963 + 13.064993 * d) % 360)
    F = math.radians((93.272 + 13.229350 * d) % 360)
    lon_ecl = L + math.radians(6.289) * math.sin(M)
    lat_ecl = math.radians(5.128) * math.sin(F)
    eps = math.radians(23.4397)
    ra = math.atan2(math.sin(lon_ecl) * math.cos(eps) - math.tan(lat_ecl) * math.sin(eps), math.cos(lon_ecl))
    dec = math.asin(math.sin(lat_ecl) * math.cos(eps) + math.cos(lat_ecl) * math.sin(eps) * math.sin(lon_ecl))
    gmst = math.radians((280.16 + 360.9856235 * d) % 360)
    ha = gmst + math.radians(lon) - ra
    latr = math.radians(lat)
    el = math.asin(math.sin(latr) * math.sin(dec) + math.cos(latr) * math.cos(dec) * math.cos(ha))
    az = math.atan2(math.sin(ha), math.cos(ha) * math.sin(latr) - math.tan(dec) * math.cos(latr))
    az_deg = (math.degrees(az) + 180.0) % 360.0
    # phase from the sun-moon elongation
    sun_l = math.radians((280.460 + 0.9856474 * d) % 360 + 1.915 * math.sin(math.radians((357.528 + 0.9856003 * d) % 360)))
    elong = math.acos(max(-1, min(1, math.cos(lon_ecl - sun_l) * math.cos(lat_ecl))))
    frac = (1 - math.cos(elong)) / 2
    return dict(azimuth=az_deg, elevation=math.degrees(el), illumination=frac, elongation=math.degrees(elong))


def clear_sky_ghi(elevation_deg):
    """Haurwitz clear-sky global horizontal irradiance (W/m2)."""
    if elevation_deg <= 0:
        return 0.0
    s = math.sin(math.radians(elevation_deg))
    return 1098.0 * s * math.exp(-0.057 / max(s, 1e-3))
