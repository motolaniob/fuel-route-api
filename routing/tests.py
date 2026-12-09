
from unittest.mock import Mock, patch

import numpy as np
import requests
from django.test import SimpleTestCase

from routing import cache
from routing.routing import get_route
from routing.route_stations import (
    haversine,
    cumulative_route_distance,
    get_stations_along_route,
)
from routing.fuel_optimizer import (
    optimize_fuel_stops,
    FuelOptimizationError,
)


class StationCacheTests(SimpleTestCase):

    def setUp(self):
        cache._station_cache = None

    def tearDown(self):
        cache._station_cache = None

    @patch("routing.cache.Station.objects.values_list")
    def test_load_station_cache(self, mock_query):
        mock_query.return_value = [
            (1, 32.7767, -96.7970, 3.45),
            (2, 41.8781, -87.6298, 3.55),
        ]

        result = cache.load_station_cache()

        self.assertIsInstance(result["id"], np.ndarray)
        self.assertEqual(result["id"].tolist(), [1, 2])
        self.assertEqual(result["lat"].tolist(), [32.7767, 41.8781])
        self.assertEqual(result["lng"].tolist(), [-96.7970, -87.6298])
        self.assertEqual(result["price"].tolist(), [3.45, 3.55])

    @patch("routing.cache.Station.objects.values_list")
    def test_empty_station_cache(self, mock_query):
        mock_query.return_value = []

        with self.assertRaises(cache.StationDataNotLoadedError):
            cache.load_station_cache()


class RoutingTests(SimpleTestCase):

    @patch("routing.routing.requests.get")
    def test_successful_route(self, mock_get):
        mock_response = Mock()
        mock_response.json.return_value = {
            "code": "Ok",
            "routes": [{
                "distance": 1609.344,
                "geometry": {
                    "coordinates": [
                        [-96.7970, 32.7767],
                        [-87.6298, 41.8781],
                    ]
                }
            }]
        }

        mock_get.return_value = mock_response

        result = get_route(
            (32.7767, -96.7970),
            (41.8781, -87.6298),
        )

        coordinates, distance = result

        self.assertEqual(distance, 1.0)
        self.assertEqual(
            coordinates,
            [(32.7767, -96.7970), (41.8781, -87.6298)],
        )

        # Verify OSRM receives longitude first.
        called_url = mock_get.call_args[0][0]

        self.assertIn(
            "-96.797,32.7767;-87.6298,41.8781",
            called_url,
        )

    @patch("routing.routing.requests.get")
    def test_no_route_found(self, mock_get):
        mock_response = Mock()
        mock_response.json.return_value = {
            "code": "NoRoute",
            "routes": [],
        }

        mock_get.return_value = mock_response

        result = get_route(
            (32.7767, -96.7970),
            (41.8781, -87.6298),
        )

        self.assertIsNone(result)

    @patch("routing.routing.requests.get")
    def test_api_error(self, mock_get):
        mock_get.side_effect = requests.Timeout("Request timed out")

        with self.assertRaises(RuntimeError):
            get_route(
                (32.7767, -96.7970),
                (41.8781, -87.6298),
            )


class RouteStationTests(SimpleTestCase):

    def setUp(self):
        self.route = [
            (32.7767, -96.7970),
            (32.8767, -96.7970),
            (32.9767, -96.7970),
        ]

        self.station_cache = {
            "id": np.array([1, 2, 3, 4]),
            "lat": np.array([
                32.7767,
                32.8267,
                32.8767,
                35.0000,
            ]),
            "lng": np.array([
                -96.7970,
                -96.7970,
                -96.7970,
                -96.7970,
            ]),
            "price": np.array([
                3.45,
                3.55,
                3.65,
                3.75,
            ]),
        }

    def test_haversine_distance(self):
        distance = haversine(
            32.7767,
            -96.7970,
            32.8767,
            -96.7970,
        )

        self.assertGreater(float(distance), 6)
        self.assertLess(float(distance), 7)

    def test_cumulative_route_distance(self):
        distances = cumulative_route_distance(self.route)

        self.assertEqual(len(distances), 3)
        self.assertEqual(distances[0], 0)
        self.assertGreater(distances[1], 6)
        self.assertGreater(distances[2], distances[1])

    def test_stations_within_route_are_returned(self):
        results = get_stations_along_route(
            self.route,
            cumulative_route_distance(self.route),
            self.station_cache,
        )

        ids = [station["id"] for station in results]

        self.assertEqual(ids, [1, 2, 3])

    def test_stations_are_sorted_by_mile_marker(self):
        results = get_stations_along_route(
            self.route,
            cumulative_route_distance(self.route),
            self.station_cache,
        )

        markers = [
            station["mile_marker"]
            for station in results
        ]

        self.assertEqual(markers, sorted(markers))

    def test_station_near_segment_is_found(self):
        route = [
            (32.7767, -96.7970),
            (32.9767, -96.7970),
        ]

        station_cache = {
            "id": np.array([10]),
            "lat": np.array([32.8767]),
            "lng": np.array([-96.7970]),
            "price": np.array([3.50]),
        }

        results = get_stations_along_route(
            route,
            cumulative_route_distance(route),
            station_cache,
        )

        self.assertEqual(len(results), 1)

        expected_marker = (
            cumulative_route_distance(route)[-1] / 2
        )

        self.assertAlmostEqual(
            results[0]["mile_marker"],
            expected_marker,
            places=2,
        )

    def test_station_within_ten_miles_is_included(self):
        # Place a station approximately eight miles north
        # of the middle of the route.
        station_cache = {
            "id": np.array([30]),
            "lat": np.array([32.8767 + 8 / 69]),
            "lng": np.array([-96.7970]),
            "price": np.array([3.50]),
        }

        results = get_stations_along_route(
            self.route,
            cumulative_route_distance(self.route),
            station_cache,
        )

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], 30)
        self.assertLess(results[0]["distance_from_route"], 10)

    def test_station_outside_ten_miles_is_excluded(self):
        station_cache = {
            "id": np.array([20]),
            "lat": np.array([33.1400]),
            "lng": np.array([-96.7970]),
            "price": np.array([3.50]),
        }

        results = get_stations_along_route(
            self.route,
            cumulative_route_distance(self.route),
            station_cache,
        )

        self.assertEqual(results, [])

    def test_empty_route(self):
        results = get_stations_along_route(
            [],
            [],
            self.station_cache,
        )

        self.assertEqual(results, [])

    def test_empty_station_cache(self):
        empty_cache = {
            "id": np.array([], dtype=int),
            "lat": np.array([], dtype=float),
            "lng": np.array([], dtype=float),
            "price": np.array([], dtype=float),
        }

        results = get_stations_along_route(
            self.route,
            cumulative_route_distance(self.route),
            empty_cache,
        )

        self.assertEqual(results, [])

    def test_invalid_chunk_size(self):
        with self.assertRaises(ValueError):
            get_stations_along_route(
                self.route,
                cumulative_route_distance(self.route),
                self.station_cache,
                chunk_size=0,
            )


class FuelOptimizerTests(SimpleTestCase):

    def make_station(self, station_id, mile, price):
        return {
            "id": station_id,
            "name": f"Station {station_id}",
            "city": "Test City",
            "state": "TX",
            "lat": 32.0,
            "lng": -96.0,
            "price": price,
            "mile_marker": mile,
            "distance_from_route": 0.5,
        }

    def test_destination_within_initial_range_is_free(self):
        result = optimize_fuel_stops(
            stations=[],
            total_distance=400,
        )

        self.assertEqual(result["stops"], [])
        self.assertEqual(result["total_fuel_cost"], 0.0)

    def test_first_station_is_cheapest_reachable(self):
        stations = [
            self.make_station(1, 200, 3.50),
            self.make_station(2, 400, 3.00),
        ]

        result = optimize_fuel_stops(
            stations=stations,
            total_distance=800,
        )

        # The initial tank is free, so the vehicle goes to
        # the cheapest reachable station first.
        self.assertEqual(result["stops"][0]["id"], 2)

    def test_cheaper_station_requires_only_enough_fuel_to_reach_it(self):
        stations = [
            self.make_station(1, 450, 3.00),
            self.make_station(2, 700, 2.00),
        ]

        result = optimize_fuel_stops(
            stations=stations,
            total_distance=1000,
        )

        # The first station is reached using the free initial tank.
        # It buys enough to reach station 2.
        self.assertEqual(
            result["stops"][0]["id"],
            1,
        )

        self.assertAlmostEqual(
            result["stops"][0]["gallons_bought"],
            20.0,
            places=5,
        )

        # At station 2, buy enough to reach the destination.
        self.assertEqual(
            result["stops"][1]["id"],
            2,
        )

        self.assertAlmostEqual(
            result["stops"][1]["gallons_bought"],
            30.0,
            places=5,
        )

        self.assertAlmostEqual(
            result["total_fuel_cost"],
            120.0,
            places=2,
        )

    def test_fills_tank_when_no_cheaper_station_is_reachable(self):
        stations = [
            self.make_station(1, 400, 4.00),
            self.make_station(2, 600, 5.00),
        ]

        result = optimize_fuel_stops(
            stations=stations,
            total_distance=1000,
        )

        first_purchase = result["stops"][0]

        # At mile 400, 10 gallons remain.
        # Filling the 50-gallon tank requires 40 gallons.
        self.assertEqual(first_purchase["id"], 1)

        self.assertAlmostEqual(
            first_purchase["gallons_bought"],
            40.0,
            places=5,
        )

        self.assertAlmostEqual(
            first_purchase["cost"],
            160.0,
            places=2,
        )

        self.assertAlmostEqual(
            result["total_fuel_cost"],
            210.0,
            places=2,
        )

    def test_unreachable_start_raises_error(self):
        stations = [
            self.make_station(1, 600, 3.50),
        ]

        with self.assertRaises(FuelOptimizationError):
            optimize_fuel_stops(
                stations=stations,
                total_distance=1000,
            )

    def test_unreachable_gap_raises_error(self):
        stations = [
            self.make_station(1, 400, 3.50),
        ]

        with self.assertRaises(FuelOptimizationError):
            optimize_fuel_stops(
                stations=stations,
                total_distance=1200,
            )

    def test_destination_purchase_is_only_enough_to_arrive(self):
        stations = [
            self.make_station(1, 400, 3.00),
        ]

        result = optimize_fuel_stops(
            stations=stations,
            total_distance=800,
        )

        # At mile 400, 100 miles of range remain.
        # The destination is 400 miles away.
        # The station sells only the additional 30 gallons needed.
        self.assertEqual(len(result["stops"]), 1)

        self.assertAlmostEqual(
            result["stops"][0]["gallons_bought"],
            30.0,
            places=5,
        )

        self.assertAlmostEqual(
            result["total_fuel_cost"],
            90.0,
            places=2,
        )

    def test_invalid_mpg_raises_error(self):
        with self.assertRaises(ValueError):
            optimize_fuel_stops(
                stations=[],
                total_distance=1000,
                mpg=0,
            )
