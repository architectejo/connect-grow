"""Schéma OpenAPI uniquement : le corps réel est construit par `services.build_home`."""
from rest_framework import serializers


class HomeBlockSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=['ok', 'error'])
    count = serializers.IntegerField()
    results = serializers.ListField(child=serializers.DictField())
    code = serializers.CharField(required=False, help_text="`block_unavailable` si le bloc est en erreur.")


class HomeBlocksSerializer(serializers.Serializer):
    categories = HomeBlockSerializer(required=False)
    cities = HomeBlockSerializer(required=False)
    posts = HomeBlockSerializer(required=False)
    events = HomeBlockSerializer(required=False)
    campaigns = HomeBlockSerializer(required=False)
    jobs = HomeBlockSerializer(required=False)


class HomeResponseSerializer(serializers.Serializer):
    generated_at = serializers.DateTimeField(
        help_text="Plus ancienne date de génération parmi les blocs renvoyés ; peut avoir jusqu'à 70 s de retard "
                  "(cache serveur par bloc : 60 s, plus une dispersion de 10 s au plus).")
    blocks = HomeBlocksSerializer()
