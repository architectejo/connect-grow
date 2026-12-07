from django.core.management.base import BaseCommand

from apps.payments import promotions_services


class Command(BaseCommand):
    help = "Expire les promotions échues (cron horaire)."

    def handle(self, *args, **options):
        self.stdout.write(f"expire_promotions : {promotions_services.expire_promotions()} promotion(s) expirée(s)")
