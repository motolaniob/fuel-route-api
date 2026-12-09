import logging
import hashlib
import re
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.core.cache import cache
from .models import Station, City, normalize_city
from .serializers import RouteRequestSerializer
from .cache import get_station_cache, StationDataNotLoadedError
from .routing import get_route
from .route_stations import get_stations_along_route, thin_route
from .fuel_optimizer import (
    optimize_fuel_stops,
    FuelOptimizationError,
)

logger = logging.getLogger(__name__)

class LocationResolutionError(Exception):
    pass



def resolve_location(value):
    """
    Resolve a location from either:

    1. Coordinates: "32.7767,-96.7970"
    2. City/state: "Dallas, TX"

    City coordinates come from the Gazetteer-backed City table.
    """

    value = value.strip()

    # Try coordinate input first.
    coordinate_match = re.fullmatch(
        r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*",
        value,
    )

    if coordinate_match:
        lat = float(coordinate_match.group(1))
        lng = float(coordinate_match.group(2))

        if not -90 <= lat <= 90:
            raise LocationResolutionError(
                "Latitude must be between -90 and 90."
            )

        if not -180 <= lng <= 180:
            raise LocationResolutionError(
                "Longitude must be between -180 and 180."
            )

        # Restrict coordinate input to the continental US.
        if not (24 <= lat <= 50 and -125 <= lng <= -66):
            raise LocationResolutionError(
                "Coordinates must be within the continental United States."
            )

        return {
            "lat": lat,
            "lng": lng,
            "label": value,
        }

    # Otherwise, expect City, STATE.
    parts = [part.strip() for part in value.rsplit(",", 1)]

    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise LocationResolutionError(
            "Enter a location as 'City, ST' or 'latitude,longitude'."
        )

    city, state = parts

    if len(state) != 2 or not state.isalpha():
        raise LocationResolutionError(
            "State must be a two-letter US abbreviation, e.g. TX."
        )

    # Normalize both inputs.
    city_key = normalize_city(city)
    state = state.upper()

    # Look up the city in the Gazetteer-backed table.
    location = City.objects.filter(
        key=city_key,
        state=state,
    ).first()

    if location is None:
        raise LocationResolutionError(
            f"City '{city}, {state}' was not found in the US city database."
        )

    return {
        "lat": location.lat,
        "lng": location.lng,
        "label": f"{location.name}, {location.state}",
    }



class RouteAPIView(APIView):

    def post(self, request):

        serializer = RouteRequestSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        start_input = serializer.validated_data["start"]
        finish_input = serializer.validated_data["finish"]

        # Normalize input for consistent cache keys.
        normalized_start = " ".join(start_input.lower().split())
        normalized_finish = " ".join(finish_input.lower().split())

        normalized_start = re.sub(r"\s*,\s*", ", ", normalized_start)
        normalized_finish = re.sub(r"\s*,\s*", ", ", normalized_finish)

        cache_identifier = (
            f"{normalized_start}|{normalized_finish}"
        )

        cache_hash = hashlib.sha256(
            cache_identifier.encode("utf-8")
        ).hexdigest()

        cache_key = f"route_response_{cache_hash}"

        # Return cached response if available.
        cached_result = cache.get(cache_key)

        if cached_result is not None:
            logger.info(
                "Route response cache hit: %s",
                cache_key,
            )
            return Response(cached_result)

        logger.info(
            "Route response cache miss: %s",
            cache_key,
        )

        # Resolve both locations.
        try:
            origin = resolve_location(start_input)
            destination = resolve_location(finish_input)

        except LocationResolutionError as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Call the routing client exactly once.
        try:
            logger.info("Calling routing service.")
            route_result = get_route(
                (origin["lat"], origin["lng"]),
                (destination["lat"], destination["lng"]),
            )
        except RuntimeError:
            logger.exception("Routing service failed.")

            return Response(
                {"error": "Routing service unavailable."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if route_result is None:
            return Response(
                {"error": "No driving route could be found between these locations."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        route_coordinates, total_distance = route_result

        # Find fuel stations within ten miles of the route.
        try:
            # Reduce route vertices and align mile markers with OSRM distance.
            route_coordinates, cumulative_miles = thin_route(
                route_coordinates,
                total_distance,
            )

            station_cache = get_station_cache()

            nearby_stations = get_stations_along_route(
                route_coordinates,
                cumulative_miles,
                station_cache,
            )
        except StationDataNotLoadedError:
            logger.warning(
                "No fuel stations found. Import station data first."
            )

            return Response(
                {
                    "error": (
                        "Fuel station data has not been imported. "
                        "Run 'python manage.py import_stations'."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        except ValueError:
            logger.exception(
                "Invalid data encountered while finding fuel stations."
            )

            return Response(
                {"error": "Could not process fuel stations along this route."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        # Run fuel-stop optimization.
        try:
            optimization = optimize_fuel_stops(
                stations=nearby_stations,
                total_distance=total_distance,
            )

        except FuelOptimizationError:
            logger.warning("Fuel optimization failed: no reachable fuel station.")

            return Response(
                {"error": "No fuel station is reachable along this route."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        except ValueError:
            logger.exception(
                "Invalid input encountered during fuel optimization."
            )

            return Response(
                {"error": "Fuel optimization failed due to invalid data."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # Retrieve complete station details for selected stops.
        selected_stop_ids = [
            stop["id"]
            for stop in optimization["stops"]
        ]

        station_details = {
            station.id: station
            for station in Station.objects.filter(
                id__in=selected_stop_ids
            )
        }

        formatted_stops = []

        for stop in optimization["stops"]:

            station = station_details.get(stop["id"])

            if station is None:
                continue

            formatted_stops.append({
                "name": station.name,
                "city": station.city,
                "state": station.state,
                "lat": station.lat,
                "lng": station.lng,
                "price": round(station.price, 3),
                "mile_marker": round(stop["mile_marker"], 2),
                "gallons_bought": round(stop["gallons_bought"], 2),
                "cost": round(stop["cost"], 2),
            })

        # GeoJSON coordinates must be [longitude, latitude].
        geojson_coordinates = [
            [lng, lat]
            for lat, lng in route_coordinates
        ]

        # Build the GeoJSON route feature.
        features = [
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": geojson_coordinates,
                },
                "properties": {
                    "name": "Driving route",
                    "type": "route",
                },
            }
        ]

        # Add one GeoJSON Point feature for every fuel stop.
        for stop in formatted_stops:
            features.append({
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [
                        stop["lng"],
                        stop["lat"],
                    ],
                },
                "properties": {
                    "name": stop["name"],
                    "price": stop["price"],
                    "gallons_bought": stop["gallons_bought"],
                    "cost": stop["cost"],
                    "mile_marker": stop["mile_marker"],
                },
            })

        geojson = {
            "type": "FeatureCollection",
            "features": features,
        }

        number_of_stops = len(formatted_stops)

        total_gallons = round(
            sum(stop["gallons_bought"] for stop in formatted_stops),
            2,
        )
        response_data = {
            "journey": {
                "start": origin["label"],
                "finish": destination["label"],
                "total_distance_miles": round(total_distance, 2),
            },
            "fuel_summary": {
                "number_of_stops": number_of_stops,
                "total_gallons_purchased": total_gallons,
                "total_fuel_cost": round(
                    optimization["total_fuel_cost"],
                    2,
                ),
            },
            "recommended_stops": formatted_stops,
            "geojson": geojson,
        }
        # Cache successful responses for one hour.
        cache.set(
            cache_key,
            response_data,
            timeout=60 * 60,
        )

        return Response(response_data)