
from rest_framework import serializers
from .models import Dht11


class DHT11serialize(serializers.ModelSerializer):

    temp = serializers.FloatField(
        required=True,
        allow_null=False
    )

    hum = serializers.FloatField(
        required=True,
        allow_null=False
    )

    class Meta:
        model = Dht11
        fields = ['id', 'temp', 'hum', 'dt']
        read_only_fields = ['id', 'dt']

    def validate_temp(self, value):

        if not 0 <= value <= 50:
            raise serializers.ValidationError(
                "Température hors limites (0 à 50 °C)."
            )

        return value

    def validate_hum(self, value):

        if not 0 <= value <= 100:
            raise serializers.ValidationError(
                "Humidité hors limites (0 à 100 %)."
            )

        return value
