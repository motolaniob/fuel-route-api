# Fuel Route API

A Django REST API that takes a start and a finish inside the USA and returns:

- the driving route, as GeoJSON you can paste into a map viewer,
- the cost-effective fuel stops along the way, assuming a 500-mile range,
- the total money spent on fuel, assuming 10 miles per gallon.

It uses the supplied fuel price file for station prices and the free public OSRM routing service for the route. Each request makes **one** call to the routing service.

## Quick start

Requires Python 3.12 or newer.

```bash
git clone https://github.com/motolaniob/fuel-route-api
cd <repo folder>

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python manage.py migrate
python manage.py import_stations
python manage.py runserver
```

The server runs at `http://127.0.0.1:8000/`.

`DJANGO_SECRET_KEY` is optional for local use. To set your own, copy `.env.example` to `.env` and edit it. If it is not set, a development-only key is used.

Restart the server after running `import_stations`, because the station data is cached in memory when the first request arrives.

## Using the API

`POST /api/route/` with a JSON body.

```json
{"start": "Dallas, TX", "finish": "Chicago, IL"}
```

`start` and `finish` can be either:

- `City, ST`, for example `Fort Worth, TX` or `Saint Louis, MO` (spelling variants such as `St.` and `Saint` both work), or
- `latitude,longitude`, for example `32.7767,-96.7970`, which must be inside the continental USA.

### Example with curl

```bash
curl -X POST http://127.0.0.1:8000/api/route/ \
  -H "Content-Type: application/json" \
  -d '{"start": "Dallas, TX", "finish": "Chicago, IL"}'
```

### Response shape

The values below are illustrative.

```json
{
  "start": "Dallas, TX",
  "finish": "Chicago, IL",
  "route": {"type": "LineString", "coordinates": [[-96.8, 32.8], "..."]},
  "geojson": {
    "type": "FeatureCollection",
    "features": [
      {"type": "Feature", "geometry": {"type": "LineString", "coordinates": ["..."]},
       "properties": {"name": "Driving route", "type": "route"}},
      {"type": "Feature", "geometry": {"type": "Point", "coordinates": [-95.0, 34.0]},
       "properties": {"name": "...", "price": 3.299, "gallons_bought": 45.0,
                      "cost": 148.46, "mile_marker": 450.2}}
    ]
  },
  "total_distance": 925.4,
  "stops": [
    {"name": "...", "city": "...", "state": "..", "lat": 0.0, "lng": 0.0,
     "price": 3.299, "mile_marker": 450.2, "gallons_bought": 45.0, "cost": 148.46}
  ],
  "total_fuel_cost": 148.46
}
```

- `geojson` is a ready-to-draw map layer. Paste it into [geojson.io](https://geojson.io) to see the route and every fuel stop.
- `total_distance` is in miles and comes from the routing service.
- `mile_marker` is how many miles into the trip the stop is.
- `route` repeats the line geometry on its own, for clients that only want the path.

### Errors

| Status | When |
|---|---|
| 400 | Missing or blank field, bad format, a city that is not in the city table, or coordinates outside the continental USA |
| 422 | The routing service found no driving route, or no fuel station is reachable on some stretch of the route |
| 502 | The routing service failed or could not be reached |

## How it works

1. **Resolve the locations.** A city name is cleaned (`Saint` to `ST`, `Fort` to `FT`, punctuation and case removed) and looked up in a table built from the US Census 2020 Gazetteer. Coordinates are used as given.
2. **One routing call.** OSRM returns the full road geometry and the total distance.
3. **Thin the route.** The geometry is cut down to about one point per mile, and the cumulative miles are rescaled so they match OSRM's total distance exactly.
4. **Find stations along the route.** Stations outside a bounding box around the route are discarded. For the rest, the nearest point on the route is found using a flat local projection and NumPy, on whole arrays at once. Stations within 10 miles of the route are kept, and each gets a mile marker.
5. **Choose the stops.** A greedy rule picks them (see below).
6. **Build the response.** Stop names come from one database lookup, and the finished answer is cached for an hour.

### The fuel-stop rule

The car starts with a full tank that costs nothing. At each station it asks:

1. Can I finish the trip from here? If so, buy just enough fuel to arrive.
2. Is there a cheaper station I can reach on a full tank? If so, buy only enough fuel to get there.
3. If not, this is the cheapest fuel in reach, so fill the tank and drive to the cheapest station within range.

If two stations share a mile marker (they are in the same town), the cheaper one is used. If a stretch of more than 500 miles has no station, the API returns a 422.

## Assumptions

- **Free starting tank.** The car starts full and that fuel is not charged, so a trip of 500 miles or less costs $0 and has no stops.
- **Vehicle.** 500 miles per tank at 10 miles per gallon, so a 50-gallon tank.
- **Duplicate prices.** Some stations appear more than once in the price file, often with different prices, and the file has no dates or fuel types to choose between them. The **median** price per station ID is used. The largest gap inside one station is $0.90, so the choice matters for a few stations.
- **Canadian stations are dropped.** The file includes provinces. The task is USA only.
- **Station coordinates are town centers.** The price file has no coordinates, and its addresses are mostly highway exit descriptions that geocoders handle poorly. Each station is placed at the center of its town using the US Census 2020 Gazetteer, joined on normalized city and state. This avoids thousands of geocoding calls and keeps requests to one external call. The trade-off is accuracy, which is why stations within 10 miles of the route count as "along" it.
- **Unmatched towns are dropped.** About 5.4 percent of stations (361 of 6,626 after deduplication) are in places the Gazetteer does not list, such as unincorporated communities, and are left out.
- **Same-named places.** When a name matches both an incorporated place and a Census Designated Place in the same state, the incorporated place is used.
- **Eight large consolidated places** (Indianapolis, Nashville, Louisville, Augusta, Athens, Butte, Milford and Greeley County) appear in the Gazetteer with names such as `Nashville-Davidson metropolitan government (balance)`. Their names are cleaned so `Nashville, TN` works.
- **Prices are static.** They come from the supplied file and do not change.
- **Alaska and Hawaii.** The price file includes them, but a road route to Alaska passes through Canada, where there are no stations, so such trips return a 422.

## Performance

- One external call per request, and nothing else leaves the machine.
- Stations are loaded into NumPy arrays once, when the first request arrives, and later requests do no database reads for them.
- Routes are thinned before any distance math, which keeps the station search small. On a long route the station search went from seconds and gigabytes of memory to a fraction of a second.
- Completed responses are cached in memory for an hour, so a repeat request skips the routing call too.
- Typical timings on my machine: Around 2s for the first request with subsequent identical requests taking under 10ms
## Project layout

```
config/                     Django settings and root URLs
routing/
  models.py                 Station and City tables, and the city-name normalizer
  views.py                  The /api/route/ endpoint
  serializers.py            Request validation
  routing.py                OSRM client (one call)
  route_stations.py         Route thinning and the station search along the route
  fuel_optimizer.py         The fuel-stop rule and cost calculation
  cache.py                  In-memory station arrays
  management/commands/
    import_stations.py      Cleans the data and loads stations and cities
data/
  fuel-prices-for-be-assessment.csv
  2020_Gaz_place_national.txt     US Census 2020 Gazetteer, places file
```

## About the data import

`python manage.py import_stations` is safe to rerun. It:

1. drops non-US rows,
2. collapses duplicate station IDs to the median price,
3. builds the city table from the Gazetteer,
4. matches stations to cities and reports how many did not match,
5. replaces the Station and City tables in a single transaction. If nothing matches, it stops before changing any data.

## What I would do next

- Place only the chosen stops precisely, by geocoding them once and caching the result, instead of using town centers.
- Add a small map page (for example Leaflet) that draws the returned route and stops.
- Add automated tests for the stop-selection rule and the city-name matching.
- Use fuel type and price dates if the data provided them.