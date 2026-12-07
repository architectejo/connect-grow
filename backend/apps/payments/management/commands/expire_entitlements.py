from django.core.management.base import BaseCommand

from apps.payments import plans_services


class Command(BaseCommand):
    help = "Expire les droits échus et clôt les achats sans paiement (cron horaire)."

    def handle(self, *args, **options):
        self.stdout.write(f"expire_entitlements : {plans_services.expire_entitlements()}")
