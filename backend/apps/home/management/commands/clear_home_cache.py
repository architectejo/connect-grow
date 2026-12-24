from django.core.management.base import BaseCommand, CommandError

from apps.home import services


class Command(BaseCommand):
    help = "Vide le cache de l'accueil public (exploitation)."

    def handle(self, *args, **options):
        if not services.invalidate():
            raise CommandError("Cache de l'accueil non vidé : cache partagé indisponible (voir le journal).")
        self.stdout.write("Cache de l'accueil vidé.")
