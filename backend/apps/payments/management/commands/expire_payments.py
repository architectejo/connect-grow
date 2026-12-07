from django.core.management.base import BaseCommand

from apps.payments import services


class Command(BaseCommand):
    help = "Interroge le fournisseur pour les paiements ouverts dont la fenêtre est échue (cron, toutes les 5 minutes)."

    def handle(self, *args, **options):
        self.stdout.write(f"expire_payments : {services.expire_due_payments()}")
