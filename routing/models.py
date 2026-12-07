from django.db import models

# Create your models here.
class Station(models.Model):
    opis_id = models.IntegerField(unique=True)
    name = models.CharField(max_length = 100)
    address = models.CharField(max_length = 100)
    city = models.CharField(max_length = 100)
    state = models.CharField(max_length = 2)
    price = models.FloatField()
    lat = models.FloatField()
    lng = models.FloatField()
