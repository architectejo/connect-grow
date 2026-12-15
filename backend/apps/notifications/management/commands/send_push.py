"""Envoie les Web Push en attente, par lot borné (cron, idempotent) : hors de la requête qui crée la notification."""
from django.core.management.base import BaseCommand

from apps.notifications import push


class Command(BaseCommand):
    help = "Envoie les notifications Web Push différées (lot borné par WEBPUSH_BATCH_SIZE)."

    def handle(self, *args, **options):
        counts = push.send_pending()
        self.stdout.write(
            f"Notifications traitées : {counts['notified']} ; envois : {counts['pushed']} ; "
            f"ignorées : {counts['skipped']} ; abandonnées : {counts['dropped']}")
