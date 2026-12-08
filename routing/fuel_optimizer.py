"""
Fuel stop optimization.

Vehicle assumptions:
- Maximum range: 500 miles
- Fuel economy: 10 MPG
- Tank capacity: 50 gallons
- Initial tank: Full and free
"""

TANK_RANGE_MILES = 500.0
FUEL_ECONOMY_MPG = 10.0
TANK_CAPACITY_GALLONS = TANK_RANGE_MILES / FUEL_ECONOMY_MPG

DISTANCE_EPSILON = 1e-9


class FuelOptimizationError(Exception):
    """Raised when the destination cannot be reached with available stations."""


def optimize_fuel_stops(
    stations,
    total_distance,
    tank_range=TANK_RANGE_MILES,
    mpg=FUEL_ECONOMY_MPG,
    tank_capacity=TANK_CAPACITY_GALLONS,
):
    """
    Determine fuel stops and calculate the total fuel cost.

    Args:
        stations: Ordered station dictionaries from Step 5.
        total_distance: Total route distance in miles.
        tank_range: Maximum vehicle range in miles.
        mpg: Vehicle fuel economy.

    Returns:
        {
            "total_distance": float,
            "stops": [...],
            "total_fuel_cost": float
        }

    The initial full tank is free and is not included in the cost.
    """

    if total_distance < 0:
        raise ValueError("Total distance cannot be negative.")

    if tank_range <= 0:
        raise ValueError("Tank range must be positive.")

    if mpg <= 0:
        raise ValueError("Fuel economy must be positive.")


    # Validate and sort stations.
    stations = sorted(
        stations,
        key=lambda station: station["mile_marker"],
    )

    for station in stations:
        marker = float(station["mile_marker"])
        price = float(station["price"])

        if marker < 0 or marker > total_distance:
            raise ValueError("Station mile marker is outside the route.")

        if price <= 0:
            raise ValueError("Station fuel price must be positive.")

    # The initial tank is full and free.
    current_position = 0.0
    fuel_remaining = tank_capacity

    current_station = None

    stops = []
    total_fuel_cost = 0.0

    # A route within the initial range requires no fuel purchase.
    if total_distance <= tank_range:
        return {
            "total_distance": float(total_distance),
            "stops": [],
            "total_fuel_cost": 0.0,
        }

    # Find the first station reachable with the free initial tank.
    reachable = [
        station
        for station in stations
        if (
            station["mile_marker"] >= current_position - DISTANCE_EPSILON
            and station["mile_marker"] - current_position
            <= tank_range + DISTANCE_EPSILON
        )
    ]

    if not reachable:
        raise FuelOptimizationError(
            "No fuel station is reachable from the starting location."
        )

    # Since the initial fuel is free, head to the cheapest reachable station.
    first_station = min(
        reachable,
        key=lambda station: (
            station["price"],
            station["mile_marker"],
        ),
    )

    travel_distance = (
        first_station["mile_marker"] - current_position
    )

    fuel_remaining -= travel_distance / mpg

    current_position = float(first_station["mile_marker"])
    current_station = first_station

    # Continue making fuel decisions at each station.
    while current_position < total_distance - DISTANCE_EPSILON:

        distance_to_destination = total_distance - current_position

        # If the destination is within one full tank's range,
        # buy only enough fuel to reach it.
        if distance_to_destination <= tank_range + DISTANCE_EPSILON:

            required_gallons = distance_to_destination / mpg

            gallons_to_buy = max(
                0.0,
                required_gallons - fuel_remaining,
            )

            if gallons_to_buy > 0:
                stop_cost = gallons_to_buy * current_station["price"]

                stops.append({
                    **current_station,
                    "gallons_bought": gallons_to_buy,
                    "cost": stop_cost,
                })

                total_fuel_cost += stop_cost
                fuel_remaining += gallons_to_buy

            break

        # Find stations ahead that can be reached with a full tank.
        reachable = [
            station
            for station in stations
            if (
                station["mile_marker"]
                > current_position + DISTANCE_EPSILON
                and station["mile_marker"] - current_position
                <= tank_range + DISTANCE_EPSILON
            )
        ]

        if not reachable:
            raise FuelOptimizationError(
                f"No fuel station is reachable after mile "
                f"{current_position:.2f}."
            )

        # Find the first station ahead that is cheaper than
        # the station where we are currently stopped.
        cheaper_stations = [
            station
            for station in reachable
            if station["price"] < current_station["price"]
        ]

        if cheaper_stations:
            # Drive to the first cheaper station.
            next_station = min(
                cheaper_stations,
                key=lambda station: (station["mile_marker"], station["price"]),
            )

            distance_to_next = (
                next_station["mile_marker"] - current_position
            )

            required_gallons = distance_to_next / mpg

            # Buy only enough to reach the cheaper station.
            gallons_to_buy = max(
                0.0,
                required_gallons - fuel_remaining,
            )

        else:
            # No cheaper station is reachable.
            # Choose the cheapest reachable station.
            next_station = min(
                reachable,
                key=lambda station: (
                    station["price"],
                    station["mile_marker"],
                ),
            )

            # Fill the tank at the current station.
            gallons_to_buy = max(
                0.0,
                tank_capacity - fuel_remaining,
            )

        # Record the purchase at the current station.
        if gallons_to_buy > 0:
            stop_cost = gallons_to_buy * current_station["price"]

            stops.append({
                **current_station,
                "gallons_bought": gallons_to_buy,
                "cost": stop_cost,
            })

            total_fuel_cost += stop_cost
            fuel_remaining += gallons_to_buy

        # Travel to the selected station.
        travel_distance = (
            next_station["mile_marker"] - current_position
        )

        fuel_used = travel_distance / mpg
        fuel_remaining -= fuel_used

        if fuel_remaining < -DISTANCE_EPSILON:
            raise FuelOptimizationError(
                "Insufficient fuel to reach the selected station."
            )

        fuel_remaining = max(0.0, fuel_remaining)

        current_position = float(next_station["mile_marker"])
        current_station = next_station

    return {
        "total_distance": float(total_distance),
        "stops": stops,
        "total_fuel_cost": round(total_fuel_cost, 2),
    }
