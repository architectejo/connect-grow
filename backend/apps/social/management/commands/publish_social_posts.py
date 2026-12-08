"""Envoie les publications sociales en attente et reprend les échecs (cron, idempotent)."""
from django.core.management.base import BaseCommand

from apps.social import services


class Command(BaseCommand):
    help = "Publie sur les pages connectées les contenus en attente ; reprend les échecs sous le plafond de tentatives."

    def handle(self, *args, **options):
        counts = services.publish_pending()
        self.stdout.write(f"Publications envoyées : {counts['sent']} ; en échec : {counts['failed']} ; ignorées : {counts['skipped']}")
