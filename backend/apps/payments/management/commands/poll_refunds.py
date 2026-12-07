from django.core.management.base import BaseCommand

from apps.payments import services


class Command(BaseCommand):
    help = "Interroge les remboursements soumis au fournisseur (cron, toutes les 10 minutes)."

    def handle(self, *args, **options):
        self.stdout.write(f"poll_refunds : {services.poll_refunds()}")
