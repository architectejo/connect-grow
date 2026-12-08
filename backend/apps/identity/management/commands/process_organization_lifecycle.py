"""Cycle de vie des organisations (ADR 0011 §6.3, §10.4) : finalise les fermetures échues (sans obligation ouverte),
applique la dormance et sa sortie, archive ou restreint les organisations sans administrateur principal. À lancer par cron
toutes les heures. Idempotente, par lots de 500 ; un délai nul (réglage `IdentitySettings`) désactive l'étape."""
from django.core.management.base import BaseCommand

from apps.identity.services import process_organization_lifecycle


class Command(BaseCommand):
    help = "Finalise les fermetures échues, applique la dormance et traite les organisations orphelines (idempotent)."

    def handle(self, *args, **options):
        summary = process_organization_lifecycle()
        if options['verbosity'] > 0:
            self.stdout.write(self.style.SUCCESS(
                f"{summary.finalized} fermeture(s) finalisée(s) ; {summary.dormant} mise(s) en dormance ; "
                f"{summary.resumed} reprise(s) ; {summary.orphans_restricted} orpheline(s) restreinte(s) ; "
                f"{summary.orphans_archived} orpheline(s) archivée(s) ; {summary.governance_lifted} restriction(s) de "
                f"gouvernance levée(s) ; {summary.restorations_voided} demande(s) de restauration classée(s) sans suite ; "
                f"{summary.name_changes_voided} demande(s) de changement de nom classée(s) sans suite ; "
                f"{summary.errors} erreur(s)."
            ))
