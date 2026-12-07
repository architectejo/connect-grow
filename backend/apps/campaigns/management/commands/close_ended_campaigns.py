"""Clôt les campagnes échues et annule les dons restés sans paiement (CDC 3.12)."""
from django.core.management.base import BaseCommand

from apps.campaigns import services


class Command(BaseCommand):
    help = "Clôt les campagnes dont la date de fin est passée ; annule les dons restés sans paiement."

    def handle(self, *args, **options):
        counts = services.close_ended()
        self.stdout.write(
            f"Campagnes clôturées : {counts['closed']} ; dons sans paiement annulés : {counts['cancelled_donations']}")
