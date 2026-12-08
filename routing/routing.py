import requests

OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
METERS_PER_MILE = 1609.344

def get_route(origin, destination):
    """
    Calculate a driving route between two (lat, lng) points.

    Returns:
        (coordinates, distance_miles) or None if no route exists.

    Coordinates are returned as (lat, lng) tuples.
    """

    origin_lat, origin_lng = origin
    dest_lat, dest_lng = destination

    # OSRM expects longitude first, latitude second.
    coordinates = (
        f"{origin_lng},{origin_lat};"
        f"{dest_lng},{dest_lat}"
    )

    url = f"{OSRM_URL}/{coordinates}"

    params = {
        "overview": "full",
        "geometries": "geojson",
    }

    try:
        response = requests.get(
            url,
            params=params,
            timeout=(3, 10),
        )
        try:
            data = response.json()
        except ValueError:
            response.raise_for_status()
            raise RuntimeError("OSRM returned invalid JSON") from None

    except requests.RequestException as exc:
        raise RuntimeError(f"OSRM request failed: {exc}") from exc

    # Handle unsuccessful routing responses.
    if data.get("code") == "NoRoute" or data.get("code") == "NoSegment":
        return None

    if data.get("code") != "Ok":
        raise RuntimeError(
            f"OSRM routing error: {data.get('message', data.get('code'))}"
        )

    routes = data.get("routes", [])

    if not routes:
        return None

    route = routes[0]

    # OSRM returns coordinates as [longitude, latitude].
    route_coordinates = [
        (lat, lng)
        for lng, lat in route["geometry"]["coordinates"]
    ]

    # OSRM distance is in meters.
    distance_miles = route["distance"] / METERS_PER_MILE

    return route_coordinates, distance_miles
