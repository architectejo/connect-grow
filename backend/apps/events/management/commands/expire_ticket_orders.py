"""Libère les places réservées par des commandes de billets non payées à temps (CDC 3.10)."""
from django.core.management.base import BaseCommand

from apps.events import services


class Command(BaseCommand):
    help = "Expire les commandes de billets dont la réservation est échue."

    def handle(self, *args, **options):
        self.stdout.write(f"Commandes expirées : {services.expire_orders()}")
