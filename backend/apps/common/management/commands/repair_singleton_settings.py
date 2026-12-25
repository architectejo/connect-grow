"""Répare les réglages à ligne unique créés hors de la clé `SINGLETON_ID` (lignes orphelines). Idempotent.

À lancer une fois après le déploiement qui force la clé des réglages (ECA-03 Q1), TOUJOURS d'abord avec `--dry-run`.

- `--dry-run` : affiche tout (valeurs comprises, bascules sensibles en tête), n'écrit ni ne journalise rien. Seule
  option qui se passe d'acteur ; avec `--actor`, ses droits sont vérifiés comme pour une écriture.
- `--actor <e-mail>` : OBLIGATOIRE pour toute écriture. Compte existant, actif, du personnel, ayant la permission
  `change_<modèle>` de chaque réglage écrit et, pour chaque champ changé, le même droit qu'au back-office (ex. les
  seuils de revue de création d'`IdentitySettings` exigent `identity.change_creation_review_settings`, groupe
  « Vérification »). Il est l'acteur de chaque entrée du journal d'audit. Sinon : refus, rien n'est écrit.
- `--allow-sensitive` : accord explicite pour les bascules sensibles (ouverture des canaux Appel / WhatsApp des
  organisations, fin du double contrôle des remboursements, arrêt des paiements ou des quotas). Sans lui : refus.
- Sans `--adopt` / `--discard` : passe automatique. Ligne unique absente et UNE orpheline : ses valeurs deviennent
  celles de la ligne unique par le même chemin que `--adopt` (validation, droits, `save()`, crochet de l'admin,
  journal de chaque champ par rapport aux valeurs par défaut), puis elle est supprimée. Ligne unique présente et
  orpheline(s) (`CONFLICT`), plusieurs orphelines sans ligne unique (`AMBIGUOUS`) ou valeurs refusées par le modèle
  (`INVALID`) : rien n'est écrasé ni choisi ; les valeurs de chaque ligne sont affichées pour trancher.
- `--adopt app.Modele=<clé>` : recopie les valeurs de cette orpheline dans la ligne unique (créée au besoin) par son
  `save()`, appelle le crochet `on_settings_changed` de l'admin s'il existe (ex. recalcul du classement), journalise
  chaque champ « ancienne -> nouvelle », puis supprime l'orpheline.
- `--discard app.Modele=<clé>` : supprime cette orpheline en journalisant ses valeurs.

Les options `--adopt` / `--discard` sont répétables. Tout est d'abord simulé (modèle, clé, valeurs, droits, bascules
sensibles) : un refus n'écrit rien. Puis les actions et la passe automatique s'exécutent dans UNE transaction (tout ou
rien). Chaque écriture est journalisée dans l'`AuditLog` avec l'acteur et l'origine « commande » dans le détail.
"""
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.common.singletons import (
    ADOPTED, AMBIGUOUS, CONFLICT, INVALID, REPAIRED, RepairError, adopt_orphan, discard_orphan,
    repair_singleton_rows, resolve_actor,
)

ACTOR_REQUIRED = ("Écriture refusée : --actor <e-mail> est obligatoire (compte du personnel, actif, ayant la "
                  "permission de modifier chaque réglage écrit). Seul --dry-run s'en passe.")


def _spec(value):
    label, sep, orphan_id = value.partition('=')
    if not sep or not label.strip() or not orphan_id.strip():
        raise CommandError(f"Format attendu : app.Modele=<clé> (reçu : {value}).")
    return label.strip(), orphan_id.strip()


def _sensitive_lines(items) -> list:
    lines = []
    for item in items:
        for change in item.sensitive:
            line = f"{item.label} : {change}"
            if line not in lines:
                lines.append(line)
    return lines


class Command(BaseCommand):
    help = ("Répare les lignes de réglages orphelines : passe automatique et choix explicites --adopt / --discard. "
            "Toujours essayer d'abord avec --dry-run ; toute écriture exige --actor <e-mail>, et une bascule sensible "
            "--allow-sensitive.")

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="Affiche tout sans rien écrire ni journaliser.")
        parser.add_argument(
            '--actor', metavar='<e-mail>',
            help="Compte du personnel qui répare (obligatoire pour écrire) : actif, avec la permission de modifier "
                 "chaque réglage écrit ; acteur du journal d'audit.")
        parser.add_argument(
            '--allow-sensitive', action='store_true',
            help="Autorise les bascules sensibles (canaux Appel / WhatsApp des organisations ouverts, double "
                 "contrôle des remboursements, paiements ou quotas désactivés).")
        parser.add_argument(
            '--adopt', action='append', default=[], metavar='app.Modele=<clé>',
            help="Recopie les valeurs de cette orpheline dans la ligne unique, puis la supprime (répétable).")
        parser.add_argument(
            '--discard', action='append', default=[], metavar='app.Modele=<clé>',
            help="Supprime cette orpheline en journalisant ses valeurs (répétable).")

    def handle(self, *args, **options):
        dry_run, allow_sensitive = options['dry_run'], options['allow_sensitive']
        actions = [(adopt_orphan, *_spec(v)) for v in options['adopt']]
        actions += [(discard_orphan, *_spec(v)) for v in options['discard']]
        self._check_targets(actions)
        if not dry_run and not options['actor']:
            raise CommandError(ACTOR_REQUIRED)
        try:
            actor = resolve_actor(options['actor']) if options['actor'] else None
            # Simulation complète d'abord : valeurs, droits de l'acteur ; rien n'est écrit si l'une échoue.
            simulated = [action(label, orphan_id, actor=actor, dry_run=True) for action, label, orphan_id in actions]
            simulated_report = repair_singleton_rows(actor=actor, dry_run=True)
            sensitive = _sensitive_lines(simulated + simulated_report)
            if dry_run:
                self._show_sensitive(sensitive, allow_sensitive)
                self._show_all(simulated, simulated_report, dry_run=True)
                return
            if sensitive and not allow_sensitive:
                raise RepairError("Bascule(s) sensible(s) refusée(s) sans --allow-sensitive : " + ' ; '.join(sensitive)
                                  + ". Rien n'est écrit.")
            with transaction.atomic():  # tout ou rien : un refus annule les écritures précédentes
                results = [action(label, orphan_id, actor=actor, allow_sensitive=allow_sensitive, dry_run=False)
                           for action, label, orphan_id in actions]
                report = repair_singleton_rows(actor=actor, allow_sensitive=allow_sensitive, dry_run=False)
        except RepairError as exc:
            raise CommandError(str(exc)) from None
        self._show_all(results, report, dry_run=False)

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

    def _show_sensitive(self, lines, allowed):
        if not lines:
            return
        state = "autorisées par --allow-sensitive" if allowed else "refusées sans --allow-sensitive"
        self.stdout.write(self.style.WARNING(f"BASCULES SENSIBLES ({state}) :"))
        for line in lines:
            self.stdout.write(self.style.WARNING(f"    ! {line}"))

    def _show_all(self, results, report, *, dry_run):
        for item in results:
            self._show_action(item, dry_run)
        if results and dry_run:
            self.stdout.write("(Simulation : la passe automatique ci-dessous lit l'état actuel, sans les actions "
                              "ci-dessus.)")
        if not report:
            self.stdout.write("Aucune ligne de réglages orpheline.")
            return
        for item in report:
            self._show_repair(item, dry_run)
        repaired = sum(1 for item in report if item.outcome == REPAIRED)
        left = len(report) - repaired
        done = "à réparer (simulation, rien n'est écrit)" if dry_run else "réparé(s)"
        self.stdout.write(f"{repaired} réglage(s) {done}, {left} cas à trancher (--adopt ou --discard).")

    def _show_rows(self, item):
        for role, key, values in item.rows:
            self.stdout.write(f"    - {role} {key} : {values}")

    def _show_changes(self, item):
        for change in item.changes or ["aucune valeur modifiée"]:
            self.stdout.write(f"    * {change}")

    def _show_action(self, item, dry_run):
        orphan = item.orphan_ids[0]
        if item.outcome == ADOPTED:
            verb = "serait adoptée" if dry_run else "adoptée"
            self.stdout.write(self.style.SUCCESS(f"{item.label} : orpheline {orphan} {verb} dans la ligne unique."))
            self._show_rows(item)
            self._show_changes(item)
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
            self._show_changes(item)
            return
        if item.outcome == CONFLICT:
            message = f"{item.label} : ligne unique présente et ligne(s) orpheline(s) {ids} ; rien n'est écrasé."
        elif item.outcome == AMBIGUOUS:
            message = f"{item.label} : plusieurs lignes orphelines ({ids}) et aucune ligne unique ; rien n'est choisi."
        elif item.outcome == INVALID:
            message = f"{'; '.join(item.problems)} Rien n'est écrit."
        else:
            message = f"{item.label} : {item.outcome}."
        self.stdout.write(self.style.WARNING(message))
        self._show_rows(item)
        first = item.orphan_ids[0]
        if item.outcome == INVALID:  # l'adoption serait refusée par la même validation
            self.stdout.write(f"    Pour trancher : --discard {item.label}={first} (elle est supprimée).")
            return
        self.stdout.write(f"    Pour trancher : --adopt {item.label}={first} (ses valeurs deviennent celles de la "
                          f"ligne unique) ou --discard {item.label}={first} (elle est supprimée).")
