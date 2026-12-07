"""Ouvre les plis des appels d'offres dont la date limite est passée (CDC §5.6). Idempotente."""
from django.core.management.base import BaseCommand

from apps.tenders import services


class Command(BaseCommand):
    help = "Ouvre (et journalise) les soumissions des appels d'offres clos."

    def handle(self, *args, **options):
        self.stdout.write(f"Appels d'offres ouverts : {services.open_due_tenders()}")
