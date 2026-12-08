from django.shortcuts import render
# Create your views here.

import re
from django.db.models import Avg
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .models import Station
from .serializers import RouteRequestSerializer
from .cache import get_station_cache
from .routing import get_route
from .route_stations import get_stations_along_route, thin_route
from .fuel_optimizer import (
    optimize_fuel_stops,
    FuelOptimizationError,
)


class LocationResolutionError(Exception):
    pass


def resolve_location(value):
    """
    Resolve a location from either:

    1. Coordinates: "32.7767,-96.7970"
    2. City/state: "Dallas, TX"

    City coordinates are calculated using the average coordinates
    of fuel stations belonging to that city and state.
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
            raise LocationResolutionError("Latitude must be between -90 and 90.")

        if not -180 <= lng <= 180:
            raise LocationResolutionError("Longitude must be between -180 and 180.")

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

    location = Station.objects.filter(
        city__iexact=city,
        state__iexact=state,
    ).aggregate(
        lat=Avg("lat"),
        lng=Avg("lng"),
    )

    if location["lat"] is None or location["lng"] is None:
        raise LocationResolutionError(
            f"No fuel station coordinates found for {city}, {state.upper()}."
        )

    return {
        "lat": location["lat"],
        "lng": location["lng"],
        "label": f"{city}, {state.upper()}",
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
            route_result = get_route(
                (origin["lat"], origin["lng"]),
                (destination["lat"], destination["lng"]),
            )

        except RuntimeError as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if route_result is None:
            return Response(
                {"error": "No driving route could be found between these locations."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        route_coordinates, total_distance = route_result

        # Find fuel stations within five miles of the route.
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
        except Exception as exc:
            return Response(
                {"error": f"Could not find fuel stations along the route: {exc}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        # Run fuel-stop optimization.
        try:
            optimization = optimize_fuel_stops(
                stations=nearby_stations,
                total_distance=total_distance,
            )

        except FuelOptimizationError as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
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

        return Response({
            "start": origin["label"],
            "finish": destination["label"],
            "route": {
                "type": "LineString",
                "coordinates": geojson_coordinates,
            },
            "total_distance": round(total_distance, 2),
            "stops": formatted_stops,
            "total_fuel_cost": round(
                optimization["total_fuel_cost"],
                2,
            ),
        })
