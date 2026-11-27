"""Rattrapage du niveau d'assurance stocké (L1-01-B9, correction de l'audit S4 ; ADR 0010 D6). Commande ponctuelle,
idempotente, non planifiée : à lancer une fois après le déploiement de la correction (et à tout moment sans effet de
bord).

Pour chaque catégorie inscrite en `HighAssuranceCategory`, chaque organisation qui la porte voit son niveau stocké
relevé au niveau exigé par ses catégories sensibles actuelles (jamais abaissé), avec la trace
`ORG_ASSURANCE_LEVEL_CHANGED` (`reason=category`, acteur nul) et ses nominations pas encore acceptées marquées pour la
revue : même service que l'admin des catégories (`persist_all_category_assurance_levels`). Une commande plutôt qu'une
migration de données : une migration `identity` ne peut pas dépendre de `moderation` (journal d'audit)."""
from django.core.management.base import BaseCommand

from apps.identity.services import persist_all_category_assurance_levels


class Command(BaseCommand):
    help = "Persiste dans le niveau d'assurance stocké celui des catégories sensibles des organisations (idempotent)."

    def handle(self, *args, **options):
        raised = persist_all_category_assurance_levels()
        if options['verbosity'] > 0:
            self.stdout.write(self.style.SUCCESS(f"{raised} organisation(s) relevée(s)."))
