"""Supprime définitivement les événements restés dans la corbeille au-delà du délai réglé (CDC 3.16, ECA-06-S7).

Délai : `EventsSettings.trash_retention_days`. Un événement qui a une commande n'est jamais supprimé. Relancer la commande
est sans effet. `--dry-run` liste ce qui serait supprimé, sans rien écrire.
"""
from django.core.management.base import BaseCommand, CommandError

from apps.events import services


class Command(BaseCommand):
    help = "Supprime définitivement les événements dont le délai de corbeille est écoulé."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="Liste les événements concernés sans rien supprimer.")

    def handle(self, *args, **options):
        if options['dry_run']:
            count = 0
            for pk, since in services.trash_due().order_by('deleted_at').values_list('pk', 'deleted_at').iterator():
                self.stdout.write(f"{pk} en corbeille depuis le {since:%d/%m/%Y}")
                count += 1
            self.stdout.write(f"Simulation : {count} événement(s) à supprimer, rien n'a été supprimé.")
            return
        purged, failed = services.purge_trash()
        if options['verbosity'] > 0:
            self.stdout.write(self.style.SUCCESS(f"{purged} événement(s) supprimé(s) définitivement."))
        if failed:
            raise CommandError(f"{failed} événement(s) non supprimé(s) : voir le journal des erreurs.")
