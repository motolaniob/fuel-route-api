
import numpy as np

from .models import Station


_station_cache = None

class StationDataNotLoadedError(Exception):
    """Raised when no fuel stations have been imported."""


def load_station_cache():
    global _station_cache

    rows = list(
        Station.objects.values_list(
            "id",
            "lat",
            "lng",
            "price",
        )
    )

    # Do not cache an empty dataset.
    # This allows a later request to retry after stations are imported.
    if not rows:
        raise StationDataNotLoadedError(
            "No fuel stations found. Run "
            "'python manage.py import_stations' first."
        )

    ids, lat, lng, price = zip(*rows)

    station_data = {
        "id": np.asarray(ids, dtype=np.int64),
        "lat": np.asarray(lat, dtype=np.float64),
        "lng": np.asarray(lng, dtype=np.float64),
        "price": np.asarray(price, dtype=np.float64),
    }

    # Validate array lengths once, during loading.
    lengths = [
        len(station_data["id"]),
        len(station_data["lat"]),
        len(station_data["lng"]),
        len(station_data["price"]),
    ]

    if len(set(lengths)) != 1:
        raise ValueError(
            "Station cache arrays have inconsistent lengths."
        )

    # Validate numeric values once, during loading.
    for field in ("lat", "lng", "price"):
        if not np.all(np.isfinite(station_data[field])):
            raise ValueError(
                f"Station cache contains invalid {field} values."
            )

    # Validate geographic coordinate ranges.
    if np.any(
        (station_data["lat"] < -90)
        | (station_data["lat"] > 90)
    ):
        raise ValueError(
            "Station cache contains invalid latitude values."
        )

    if np.any(
        (station_data["lng"] < -180)
        | (station_data["lng"] > 180)
    ):
        raise ValueError(
            "Station cache contains invalid longitude values."
        )

    # Fuel prices must be positive.
    if np.any(station_data["price"] <= 0):
        raise ValueError(
            "Station cache contains invalid fuel prices."
        )

    # Cache only after all validation succeeds.
    _station_cache = station_data

    return _station_cache


def get_station_cache():
    if _station_cache is None:
        return load_station_cache()

    return _station_cache
