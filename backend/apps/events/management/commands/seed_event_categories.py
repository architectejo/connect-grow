"""Catégories d'événements de départ (doc03 §9), lues dans `apps/events/seed/initial_categories.json`.

À lancer une fois par environnement, jamais au démarrage du conteneur : la commande recréerait une catégorie supprimée par
le personnel. Elle crée ce qui manque (ni le slug ni le nom n'existent) et ne modifie rien : un nom, un ordre ou un état
changé dans le back-office est conservé.
"""
import json
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db.models import Q

from apps.catalog.services import normalize_key
from apps.events.models import EventCategory

SEED_FILE = Path(__file__).resolve().parents[2] / 'seed' / 'initial_categories.json'


class Command(BaseCommand):
    help = "Crée les catégories d'événements de départ (idempotent)."

    def handle(self, *args, **options):
        created = 0
        for values in json.loads(SEED_FILE.read_text(encoding='utf-8')):
            if not EventCategory.objects.filter(
                    Q(slug=values['slug']) | Q(name_key=normalize_key(values['name']))).exists():
                EventCategory.objects.create(**values)
                created += 1
        if options['verbosity'] > 0:
            self.stdout.write(self.style.SUCCESS(f"Catégories d'événements de départ : {created} créée(s)."))
