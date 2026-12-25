"""Répare les réglages à ligne unique créés hors de la clé `SINGLETON_ID` (lignes orphelines). Idempotent.

À lancer une fois après le déploiement qui force la clé des réglages (ECA-03 Q1), d'abord avec `--dry-run`.

- Sans option : passe automatique. Ligne unique absente et UNE orpheline : l'orpheline est recopiée à la clé unique
  puis supprimée. Ligne unique présente et orpheline(s) (`CONFLICT`) ou plusieurs orphelines sans ligne unique
  (`AMBIGUOUS`) : rien n'est écrasé ni choisi ; les valeurs de chaque ligne sont affichées pour trancher.
- `--adopt app.Modele=<clé>` : recopie les valeurs de cette orpheline dans la ligne unique (créée au besoin) par son
  `save()`, appelle le crochet `on_settings_changed` de l'admin s'il existe (ex. recalcul du classement), journalise
  chaque champ « ancienne -> nouvelle », puis supprime l'orpheline ; le tout dans une transaction.
- `--discard app.Modele=<clé>` : supprime cette orpheline en journalisant ses valeurs.
- `--dry-run` : affiche tout (valeurs comprises), n'écrit ni ne journalise rien.

Les options `--adopt` / `--discard` sont répétables ; toutes sont vérifiées (modèle, clé, valeurs) avant la première
écriture, puis exécutées dans une seule transaction (tout ou rien), avant la passe automatique. Chaque écriture est
journalisée dans l'`AuditLog` sans acteur, avec l'origine « commande » dans le détail.
"""
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.common.singletons import (
    ADOPTED, AMBIGUOUS, CONFLICT, REPAIRED, RepairError, adopt_orphan, discard_orphan, repair_singleton_rows,
)


def _spec(value):
    label, sep, orphan_id = value.partition('=')
    if not sep or not label.strip() or not orphan_id.strip():
        raise CommandError(f"Format attendu : app.Modele=<clé> (reçu : {value}).")
    return label.strip(), orphan_id.strip()


class Command(BaseCommand):
    help = ("Répare les lignes de réglages orphelines : passe automatique sans risque, et choix explicites "
            "--adopt / --discard pour les cas à trancher. Toujours essayer d'abord avec --dry-run.")

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="Affiche tout sans rien écrire ni journaliser.")
        parser.add_argument(
            '--adopt', action='append', default=[], metavar='app.Modele=<clé>',
            help="Recopie les valeurs de cette orpheline dans la ligne unique, puis la supprime (répétable).")
        parser.add_argument(
            '--discard', action='append', default=[], metavar='app.Modele=<clé>',
            help="Supprime cette orpheline en journalisant ses valeurs (répétable).")

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        actions = [(adopt_orphan, *_spec(v)) for v in options['adopt']]
        actions += [(discard_orphan, *_spec(v)) for v in options['discard']]
        self._check_targets(actions)
        try:
            for action, label, orphan_id in actions:  # simulation d'abord : rien n'est écrit si l'une échoue
                action(label, orphan_id, dry_run=True)
            with transaction.atomic():  # tout ou rien : une action refusée annule les précédentes
                results = [action(label, orphan_id, dry_run=dry_run) for action, label, orphan_id in actions]
        except RepairError as exc:
            raise CommandError(str(exc)) from None
        for item in results:
            self._show_action(item, dry_run)
        if results and dry_run:
            self.stdout.write("(Simulation : la passe automatique ci-dessous lit l'état actuel, sans les actions "
                              "ci-dessus.)")
        report = repair_singleton_rows(dry_run=dry_run)
        if not report:
            self.stdout.write("Aucune ligne de réglages orpheline.")
            return
        for item in report:
            self._show_repair(item, dry_run)
        repaired = sum(1 for item in report if item.outcome == REPAIRED)
        left = len(report) - repaired
        done = "à réparer (simulation, rien n'est écrit)" if dry_run else "réparé(s)"
        self.stdout.write(f"{repaired} réglage(s) {done}, {left} cas à trancher (--adopt ou --discard).")

    @staticmethod
    def _check_targets(actions):
        seen, adopted = set(), set()
        for action, label, orphan_id in actions:
            try:
                key = (label.lower(), str(uuid.UUID(orphan_id)))
            except ValueError:
                raise CommandError(f"Identifiant invalide : {orphan_id}.") from None
            if key in seen:
                raise CommandError(f"{label}={orphan_id} est demandé deux fois.")
            seen.add(key)
            if action is adopt_orphan:
                if label.lower() in adopted:
                    raise CommandError(f"{label} : une seule orpheline peut être adoptée par réglage.")
                adopted.add(label.lower())

    def _show_rows(self, item):
        for role, key, values in item.rows:
            self.stdout.write(f"    - {role} {key} : {values}")

    def _show_action(self, item, dry_run):
        orphan = item.orphan_ids[0]
        if item.outcome == ADOPTED:
            verb = "serait adoptée" if dry_run else "adoptée"
            self.stdout.write(self.style.SUCCESS(f"{item.label} : orpheline {orphan} {verb} dans la ligne unique."))
            self._show_rows(item)
            for change in item.changes or ["aucune valeur modifiée"]:
                self.stdout.write(f"    * {change}")
        else:
            verb = "serait supprimée" if dry_run else "supprimée"
            self.stdout.write(self.style.SUCCESS(f"{item.label} : orpheline {orphan} {verb}."))
            self._show_rows(item)

    def _show_repair(self, item, dry_run):
        ids = ', '.join(item.orphan_ids)
        if item.outcome == REPAIRED:
            verb = "serait réparé" if dry_run else "réparé"
            self.stdout.write(self.style.SUCCESS(
                f"{item.label} : {verb} (ligne orpheline {ids} recopiée à la clé unique puis supprimée)."))
            if dry_run:
                self._show_rows(item)
            return
        if item.outcome == CONFLICT:
            message = f"{item.label} : ligne unique présente et ligne(s) orpheline(s) {ids} ; rien n'est écrasé."
        elif item.outcome == AMBIGUOUS:
            message = f"{item.label} : plusieurs lignes orphelines ({ids}) et aucune ligne unique ; rien n'est choisi."
        else:
            message = f"{item.label} : {item.outcome}."
        self.stdout.write(self.style.WARNING(message))
        self._show_rows(item)
        first = item.orphan_ids[0]
        self.stdout.write(f"    Pour trancher : --adopt {item.label}={first} (ses valeurs deviennent celles de la "
                          f"ligne unique) ou --discard {item.label}={first} (elle est supprimée).")
