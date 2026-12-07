import numpy as np

from .models import Station


_station_cache = None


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

    if rows:
        ids, lat, lng, price = zip(*rows)
    else:
        ids, lat, lng, price = [], [], [], []

    _station_cache = {
        "id": np.array(ids, dtype=np.int64),
        "lat": np.array(lat, dtype=np.float64),
        "lng": np.array(lng, dtype=np.float64),
        "price": np.array(price, dtype=np.float64),
    }

    return _station_cache


def get_station_cache():
    if _station_cache is None:
        return load_station_cache()

    return _station_cache
