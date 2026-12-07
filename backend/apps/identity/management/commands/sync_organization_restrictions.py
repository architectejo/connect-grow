"""Expiration des restrictions d'organisation échues et resynchronisation des résumés dénormalisés (ADR 0011 §10.4).
À lancer par cron toutes les 10 minutes. Idempotente. Échec fermé : une mesure échue reste appliquée au plus la période
du cron, jamais moins."""
from django.core.management.base import BaseCommand

from apps.identity.services import expire_organization_restrictions, sync_restriction_summaries


class Command(BaseCommand):
    help = "Fait expirer les restrictions échues et recalcule les résumés de restrictions (idempotent)."

    def handle(self, *args, **options):
        expired = expire_organization_restrictions()
        corrected = sync_restriction_summaries()
        if options['verbosity'] > 0:
            self.stdout.write(self.style.SUCCESS(f"{expired} restriction(s) échue(s) ; {corrected} résumé(s) corrigé(s)."))
