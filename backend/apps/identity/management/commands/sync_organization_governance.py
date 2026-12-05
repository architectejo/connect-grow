"""Resynchronisation de la gouvernance des organisations (ADR 0010 §6.5, L1-01-B10, décision client Q17). À lancer par
cron, toutes les heures.

1. Recalcule l'état « administration à régulariser » (`primary_admin_state`) de toutes les organisations et corrige les
   écarts : sanction posée ou échue sans passage par le service des comptes, écriture directe en base, rattrapage après
   la migration. Chaque correction est journalisée (`cause=sync`), annoncée à l'équipe et suivie par la visibilité des
   offres.
2. Fait expirer les nominations d'administrateur principal échues.
3. Purge les nominations closes depuis plus de `invitation_history_days` jours (l'audit reste).

Idempotente. Aucun rôle, aucun statut ne change : aucune promotion ni réactivation automatique."""
from django.core.management.base import BaseCommand

from apps.identity.services import sync_organization_governance


class Command(BaseCommand):
    help = "Resynchronise l'état d'administration des organisations et les nominations échues (idempotent)."

    def handle(self, *args, **options):
        result = sync_organization_governance()
        if options['verbosity'] > 0:
            self.stdout.write(self.style.SUCCESS(
                f"{result.states_changed} état(s) corrigé(s) ; {result.nominations_expired} nomination(s) "
                f"expirée(s), {result.nominations_purged} purgée(s).",
            ))
