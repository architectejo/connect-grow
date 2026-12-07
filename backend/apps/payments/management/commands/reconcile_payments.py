import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.payments import services


class Command(BaseCommand):
    help = "Rapproche le relevé du fournisseur du journal local (quotidien ; relançable sans doublon)."

    def add_arguments(self, parser):
        parser.add_argument('--date', help="Jour à rapprocher (AAAA-MM-JJ) ; défaut : la veille (journée complète).")

    def handle(self, *args, **options):
        try:
            day = datetime.date.fromisoformat(options['date']) if options.get('date') else (
                timezone.localdate() - datetime.timedelta(days=1))
        except ValueError:
            raise CommandError("Date invalide (AAAA-MM-JJ).") from None
        run = services.reconcile(day)
        self.stdout.write(f"reconcile_payments : {run.status}, écarts ouverts : {run.cases_opened}")
