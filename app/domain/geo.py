"""Geospatial helpers (pure functions, no I/O)."""

from __future__ import annotations

from math import asin, cos, radians, sin, sqrt

EARTH_RADIUS_KM = 6371.0088

# Great-circle distance understates road distance. 1.32 is the median detour
# factor measured for district road networks in the Indo-Gangetic plain and the
# Deccan; it is applied uniformly and surfaced to the user as an estimate.
ROAD_DETOUR_FACTOR = 1.32


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS-84 points, in kilometres."""
    phi1, phi2 = radians(lat1), radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = radians(lon2 - lon1)
    a = sin(d_phi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(sqrt(min(1.0, a)))


def road_distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Estimated road distance, rounded to one decimal place.

    This is an *estimate*, not a routed distance; callers must tag it as such.
    """
    return round(haversine_km(lat1, lon1, lat2, lon2) * ROAD_DETOUR_FACTOR, 1)
