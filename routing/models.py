
import re

from django.db import models


def normalize_city(city):
    """
    Normalize a single city name for consistent matching.

    Examples:
        Fort Worth       -> FT WORTH
        ft. worth        -> FT WORTH
        Saint Louis      -> ST LOUIS
        Mount Vernon     -> MT VERNON
    """

    city = str(city).strip().upper()

    # Remove periods.
    city = city.replace(".", "")

    # Normalize common prefixes.
    replacements = {
        r"^SAINT\s+": "ST ",
        r"^MOUNT\s+": "MT ",
        r"^FORT\s+": "FT ",
        r"^MC\s+": "MC",
    }

    for pattern, replacement in replacements.items():
        city = re.sub(pattern, replacement, city)


    return city.strip()


class Station(models.Model):
    opis_id = models.IntegerField(unique=True)
    name = models.CharField(max_length=100)
    address = models.CharField(max_length=100)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    price = models.FloatField()
    lat = models.FloatField()
    lng = models.FloatField()


class City(models.Model):
    key = models.CharField(max_length=100, db_index=True)
    name = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    lat = models.FloatField()
    lng = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["key", "state"],
                name="unique_city_key_state",
            )
        ]

    def __str__(self):
        return f"{self.name}, {self.state}"
