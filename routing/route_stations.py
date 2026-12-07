
import numpy as np


EARTH_RADIUS_MILES = 3958.7613
MAX_DISTANCE_MILES = 5.0


def haversine(lat1, lng1, lat2, lng2):
    """
    Calculate the great-circle distance between coordinates in miles.

    Supports NumPy arrays and broadcasting.
    """

    lat1, lng1, lat2, lng2 = map(
        np.radians,
        (lat1, lng1, lat2, lng2),
    )

    dlat = lat2 - lat1
    dlng = lng2 - lng1

    a = (
        np.sin(dlat / 2) ** 2
        + np.cos(lat1)
        * np.cos(lat2)
        * np.sin(dlng / 2) ** 2
    )

    a = np.clip(a, 0, 1)

    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(a))


def cumulative_route_distance(route_coordinates):
    """
    Calculate cumulative distance in miles at every route vertex.

    Input:
        [(lat, lng), (lat, lng), ...]

    Output:
        NumPy array of cumulative distances.
    """

    route = np.asarray(route_coordinates, dtype=float)

    if route.ndim != 2 or route.shape[1] != 2:
        raise ValueError("Route coordinates must have shape (n, 2).")

    if len(route) == 0:
        return np.array([], dtype=float)

    if not np.isfinite(route).all():
        raise ValueError("Route coordinates must be finite.")

    if np.any(np.abs(route[:, 0]) > 90) or np.any(
        np.abs(route[:, 1]) > 180
    ):
        raise ValueError("Invalid latitude or longitude.")

    if len(route) == 1:
        return np.array([0.0])

    segment_distances = haversine(
        route[:-1, 0],
        route[:-1, 1],
        route[1:, 0],
        route[1:, 1],
    )

    return np.concatenate(
        ([0.0], np.cumsum(segment_distances))
    )


def get_stations_along_route(
    route_coordinates,
    station_cache,
    max_distance=MAX_DISTANCE_MILES,
    chunk_size=1000,
):
    """
    Find stations within max_distance miles of a route.

    Each station receives a mile marker representing its nearest
    position along the route.

    Returns a list of dictionaries sorted by mile marker.
    """

    route = np.asarray(route_coordinates, dtype=float)

    if route.size == 0:
        return []

    if route.ndim != 2 or route.shape[1] != 2:
        raise ValueError("Route coordinates must have shape (n, 2).")

    if len(route) == 0:
        return []

    if len(route) < 2:
        raise ValueError("Route must contain at least two coordinates.")

    if not np.isfinite(route).all():
        raise ValueError("Route coordinates must be finite.")

    if np.any(np.abs(route[:, 0]) > 90) or np.any(
        np.abs(route[:, 1]) > 180
    ):
        raise ValueError("Invalid route coordinates.")

    if not 0 < max_distance <= 100:
        raise ValueError("max_distance must be between 0 and 100 miles.")

    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")

    # Get station arrays.
    station_ids = np.asarray(station_cache["id"])
    station_lats = np.asarray(station_cache["lat"], dtype=float)
    station_lngs = np.asarray(station_cache["lng"], dtype=float)
    station_prices = np.asarray(station_cache["price"], dtype=float)

    lengths = {
        len(station_ids),
        len(station_lats),
        len(station_lngs),
        len(station_prices),
    }

    if len(lengths) != 1:
        raise ValueError("Station cache arrays must have equal lengths.")

    if not all(
        np.isfinite(values).all()
        for values in (station_lats, station_lngs, station_prices)
    ):
        raise ValueError("Station cache contains invalid values.")

    if np.any(np.abs(station_lats) > 90) or np.any(
        np.abs(station_lngs) > 180
    ):
        raise ValueError("Station cache contains invalid coordinates.")

    # Calculate cumulative route distance.
    cumulative_miles = cumulative_route_distance(route)

    route_lats = route[:, 0]
    route_lngs = route[:, 1]

    if len(station_ids) == 0:
        return []

    # Bounding-box prefilter.
    # A conservative margin is used to avoid excluding nearby stations.
    lat_margin = max_distance / 69.0

    max_abs_lat = min(
        89.9,
        np.max(np.abs(route_lats)) + lat_margin,
    )

    lng_margin = max_distance / (
        69.0 * np.cos(np.radians(max_abs_lat))
    )

    candidate_mask = (
        (station_lats >= route_lats.min() - lat_margin)
        & (station_lats <= route_lats.max() + lat_margin)
        & (station_lngs >= route_lngs.min() - lng_margin)
        & (station_lngs <= route_lngs.max() + lng_margin)
    )

    candidate_indices = np.flatnonzero(candidate_mask)

    if len(candidate_indices) == 0:
        return []

    # Convert route coordinates into a local planar projection.
    mean_lat = np.radians(np.mean(route_lats))

    route_x = (
        np.radians(route_lngs)
        * EARTH_RADIUS_MILES
        * np.cos(mean_lat)
    )

    route_y = np.radians(route_lats) * EARTH_RADIUS_MILES

    # Calculate route segment vectors.
    dx = np.diff(route_x)
    dy = np.diff(route_y)

    segment_lengths_squared = dx**2 + dy**2

    # Avoid division by zero for duplicate route vertices.
    denominator = np.maximum(
        segment_lengths_squared,
        1e-12,
    )

    results = []

    # Process stations in chunks to control memory consumption.
    for start in range(0, len(candidate_indices), chunk_size):

        indices = candidate_indices[
            start:start + chunk_size
        ]

        station_x = (
            np.radians(station_lngs[indices])
            * EARTH_RADIUS_MILES
            * np.cos(mean_lat)
        )

        station_y = (
            np.radians(station_lats[indices])
            * EARTH_RADIUS_MILES
        )

        # Calculate station positions relative to each segment.
        px = station_x[:, None] - route_x[:-1]
        py = station_y[:, None] - route_y[:-1]

        # Project each station onto every route segment.
        t = np.clip(
            (px * dx + py * dy) / denominator,
            0,
            1,
        )

        closest_x = route_x[:-1] + t * dx
        closest_y = route_y[:-1] + t * dy

        # Calculate distance from station to each segment.
        distances = np.sqrt(
            (station_x[:, None] - closest_x) ** 2
            + (station_y[:, None] - closest_y) ** 2
        )

        # Find nearest segment for each station.
        nearest_segments = np.argmin(distances, axis=1)

        nearest_distances = distances[
            np.arange(len(indices)),
            nearest_segments,
        ]

        # Keep stations within the requested distance.
        keep = nearest_distances <= max_distance

        for i in np.flatnonzero(keep):

            segment_index = nearest_segments[i]

            # Interpolate mile marker along the nearest segment.
            mile_marker = (
                cumulative_miles[segment_index]
                + t[i, segment_index]
                * (
                    cumulative_miles[segment_index + 1]
                    - cumulative_miles[segment_index]
                )
            )

            station_index = indices[i]

            results.append({
                "id": int(station_ids[station_index]),
                "lat": float(station_lats[station_index]),
                "lng": float(station_lngs[station_index]),
                "price": float(station_prices[station_index]),
                "distance_from_route": float(nearest_distances[i]),
                "mile_marker": float(mile_marker),
            })

    # Sort stations in driving order.
    results.sort(key=lambda station: station["mile_marker"])

    return results
