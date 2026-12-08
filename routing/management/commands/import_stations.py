from django.core.management import BaseCommand, CommandError
import pandas as pd
from django.conf import settings
from routing.models import Station, City, normalize_city
from django.db import transaction



class Command(BaseCommand):
    help = 'Imports Stations data and merge with long and lat'
    def handle(self, *args, **options):
        # Handling Station Data
        df = pd.read_csv(settings.BASE_DIR / 'data' / 'fuel-prices-for-be-assessment.csv')
        header_mapping = {'OPIS Truckstop ID':'opis_id','Truckstop Name':'name','Address':'address','City':'city','State':'state','Retail Price':'price'}
        df.rename(columns=header_mapping, inplace=True)
        df = df[['opis_id','name','address','city','state','price']]
        rows_read = len(df)
        self.stdout.write(f"Rows read: {rows_read}")
        us_states = 'AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC'.split()
        df["state"] = df["state"].str.strip().str.upper()
        filter_mask = df["state"].isin(us_states)
        self.stdout.write(str(df[~filter_mask]["state"].value_counts()))
        df = df[filter_mask]
        dropped_non_us = rows_read - len(df)
        self.stdout.write(str(dropped_non_us) + " rows dropped because they are not US states")

        # Calculating spread for data on duplicate opus_ids
        dup_count = df["opis_id"].duplicated().sum()
        self.stdout.write(f"Extra rows because of Duplicate OPIS IDs: {dup_count}")

        if dup_count > 0:
            stats = df.groupby("opis_id")["price"].agg(["max", "min", "size"])
            repeated = stats[stats["size"] > 1].copy()
            repeated["spread"] = repeated["max"] - repeated["min"]
            self.stdout.write(f"IDs with repeats: {len(repeated)}")
            self.stdout.write(str(repeated["spread"].describe()))
            self.stdout.write(str(repeated.sort_values("spread", ascending=False).head(3)))

        # Dedupe based on opus_id
        df = df.groupby("opis_id", as_index= False).agg({'name':'first','address':'first','city':'first','state':'first','price':'median'})
        dropped_opis_id_dedupe = rows_read - len(df) - dropped_non_us
        self.stdout.write(str(dropped_opis_id_dedupe) + " rows dropped from deduplicating based on opis ID, median price is used for duplicate IDs")

        # Handling Long/Lat Data for States
        gaz = pd.read_csv(settings.BASE_DIR / 'data' / '2020_Gaz_place_national.txt', sep= '\t',dtype=str)
        gaz.columns = gaz.columns.str.strip()
        gaz = gaz[['USPS', 'NAME', 'INTPTLAT', 'INTPTLONG']]
        gaz = gaz.rename(columns={'USPS': 'state', 'NAME': 'city',
                                  'INTPTLAT': 'lat', 'INTPTLONG': 'lng'})
        gaz['lat'] = gaz['lat'].astype(float)
        gaz['lng'] = gaz['lng'].astype(float)
        self.stdout.write(f"Gazetteer rows: {len(gaz)}")

        # Normalize state abbreviations.
        gaz["state"] = gaz["state"].str.strip().str.upper()

        # Normalize city names using the shared function.
        df["city_key"] = df["city"].map(normalize_city)
        gaz["city_key"] = gaz["city"].map(normalize_city)

        # Handle Gazetteer entries marked as (balance).
        # These represent the main city rather than an individual
        # municipality or government subdivision.

        balance_mask = gaz["city"].str.contains(
            r"\(balance\)",
            case=False,
            na=False,
        )

        balance_keys = (
            gaz.loc[balance_mask, "city"]
            .str.upper()
            .str.replace(
                r"\s*\(BALANCE\)$",
                "",
                regex=True,
            )
            .str.replace(
                r"\s+(METROPOLITAN GOVERNMENT|METRO GOVERNMENT|"
                r"UNIFIED GOVERNMENT|CONSOLIDATED GOVERNMENT|CITY)$",
                "",
                regex=True,
            )
            .str.split(r"[-/]", n=1)
            .str[0]
            .str.strip()
        )

        gaz.loc[balance_mask, "city_key"] = balance_keys

        gaz.loc[balance_mask, "name"] = (
            balance_keys.str.title()
        )
        # Preserve original Gazetteer capitalization for display.
        # Remove only the place-type suffix, without changing the name.
        gaz["name"] = (
            gaz["city"]
            .str.replace(
                r"\s+(CITY AND BOROUGH|CITY|TOWN|VILLAGE|CDP|BOROUGH|"
                r"MUNICIPALITY|TOWNSHIP|PLANTATION|COMUNIDAD|ZONA URBANA)"
                r"(?=\s*(?:\(balance\))?\s*$)",
                "",
                regex=True,
                case=False,
            )
            .str.strip()
        )
        gaz["city_key"] = gaz["name"].map(normalize_city)
        gaz.loc[balance_mask, "city_key"] = balance_keys
        gaz.loc[balance_mask, "name"] = balance_keys.str.title()
        # One row per (city, state)
        gaz_before = len(gaz)
        gaz['is_cdp'] = gaz['city'].str.upper().str.endswith(' CDP')
        gaz = gaz.sort_values('is_cdp', kind='stable')
        gaz = gaz.drop_duplicates(subset=['city_key', 'state'])
        self.stdout.write(f"Gazetteer rows {gaz_before} -> {len(gaz)} after dropping duplicate city/state pairs")

        # Merge stations onto city coordinates
        stations_before = len(df)
        merged = df.merge(gaz[['city_key','state','lng','lat']], how='left', on=['city_key', 'state'], validate='m:1')
        self.stdout.write(f"Stations before merge: {stations_before}, after: {len(merged)}")

        # Unmatched report, then drop
        unmatched_mask = merged['lat'].isna() | merged['lng'].isna()
        unmatched_count = int(unmatched_mask.sum())
        unmatched_pct = unmatched_count / len(merged) * 100
        self.stdout.write(f"Unmatched: {unmatched_count} ({unmatched_pct:.1f}%)")
        samples = merged[unmatched_mask][['city_key', 'state']].drop_duplicates().head(20)
        self.stdout.write(samples.to_string(index=False))
        self.stdout.write(str(merged[unmatched_mask]['state'].value_counts().head(10)))

        df = merged[~unmatched_mask].reset_index(drop=True)
        self.stdout.write(f"Stations with coordinates: {len(df)}")

        # Build City objects from the deduplicated Gazetteer.
        cities = [
            City(
                key=row.city_key,
                name=row.name,
                state=row.state,
                lat=row.lat,
                lng=row.lng,
            )
            for row in gaz.itertuples(index=False)
        ]

        if not cities:
            raise CommandError("No cities found in the Gazetteer file")

        stations = [
            Station(
                opis_id=row.opis_id,
                name=row.name,
                address=row.address,
                city=row.city,
                state=row.state,
                price=row.price,
                lat=row.lat,
                lng=row.lng,
            )
            for row in df.itertuples(index=False)
        ]
        if not stations:
            raise CommandError("No stations found to import from the file")

        with transaction.atomic():
            # Replace existing data.
            Station.objects.all().delete()
            City.objects.all().delete()

            # Import new data.
            Station.objects.bulk_create(
                stations,
                batch_size=1000,
            )

            City.objects.bulk_create(
                cities,
                batch_size=1000,
            )

        self.stdout.write(
            self.style.SUCCESS(f"Successfully imported {len(stations)} stations")
        )