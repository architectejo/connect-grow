"""Échéances des abonnements : rappels de renouvellement, retards et expirations (CDC 3.11). Ne débite jamais."""
from django.core.management.base import BaseCommand

from apps.subscriptions import services


class Command(BaseCommand):
    help = ("Envoie les rappels de renouvellement (7 jours et 1 jour avant l'échéance), passe les abonnements échus en "
            "retard puis expirés. Aucun prélèvement automatique : le renouvellement est un nouveau paiement de l'abonné.")

    def handle(self, *args, **options):
        counts = services.run_due()
        self.stdout.write(
            f"Rappels : {counts['reminders']} ; en retard : {counts['past_due']} ; expirés : {counts['expired']} ; "
            f"périodes sans paiement annulées : {counts['cancelled_charges']}")
