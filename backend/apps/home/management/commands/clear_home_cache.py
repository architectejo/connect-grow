from django.core.management.base import BaseCommand

from apps.home import services


class Command(BaseCommand):
    help = "Vide le cache de l'accueil public (exploitation)."

    def handle(self, *args, **options):
        services.invalidate()
        self.stdout.write("Cache de l'accueil vidé.")
