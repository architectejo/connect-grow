"""Verrou de ligne portable SQLite / MySQL (ADR 0009, décision D9).

Pourquoi pas `select_for_update()` : SQLite l'ignore sans erreur, donc aucun test local ne
prouverait la sérialisation. Ici le verrou est une écriture : `UPDATE ... SET lock_seq = lock_seq + 1`.
  - SQLite : l'écriture prend le verrou d'écriture de la base ; les autres écrivains attendent
    (`OPTIONS.timeout`) jusqu'à la fin de la transaction.
  - MySQL/InnoDB : l'écriture pose un verrou exclusif sur la ligne jusqu'au commit.

Usage : le modèle porteur déclare `lock_seq = models.PositiveIntegerField(default=0)`.

    with transaction.atomic():
        lock_row(Payment, payment_id)      # PREMIÈRE instruction du bloc atomic
        payment = Payment.objects.get(pk=payment_id)   # lecture ensuite, état stable
        ...

Règles :
  - appeler `lock_row` AVANT toute lecture de la ligne verrouillée, en première instruction de la
    transaction : y compris dans un `atomic` imbriqué ou un `TestCase` (enveloppé dans une transaction).
    Sous MySQL REPEATABLE READ l'instantané est pris à la première lecture de la transaction englobante :
    une lecture antérieure de cette ligne peut être périmée même après `lock_row` ;
  - exige une transaction ouverte (`LockOutsideTransaction` sinon) : hors transaction, le
    verrou serait relâché aussitôt et ne protégerait rien ;
  - ne verrouiller qu'une ligne à la fois ; plusieurs lignes : toujours dans l'ordre croissant des
    clés primaires, pour éviter les interblocages (deadlocks) ;
  - la transaction doit rester courte : aucun appel réseau (fournisseur de paiement) sous le verrou.
"""
from django.core.exceptions import FieldDoesNotExist
from django.db import connections, router
from django.db.models import F


class LockTargetMissing(Exception):
    """La ligne à verrouiller n'existe pas (ou plus)."""


class LockModelInvalid(Exception):
    """Le modèle ne déclare pas le champ `lock_seq`."""


class LockOutsideTransaction(Exception):
    """`lock_row` a été appelé hors d'un bloc `transaction.atomic()`."""


def lock_row(model, pk, using=None):
    """Verrouille la ligne `model(pk=pk)` jusqu'à la fin de la transaction courante."""
    try:
        model._meta.get_field('lock_seq')
    except FieldDoesNotExist:
        raise LockModelInvalid(
            f"{model.__name__} doit déclarer lock_seq = models.PositiveIntegerField(default=0)."
        ) from None
    alias = using or router.db_for_write(model)
    if not connections[alias].in_atomic_block:
        raise LockOutsideTransaction(
            "lock_row doit être appelé dans un bloc transaction.atomic()."
        )
    updated = model._default_manager.using(alias).filter(pk=pk).update(lock_seq=F('lock_seq') + 1)
    if updated == 0:
        raise LockTargetMissing(f"{model.__name__} {pk} introuvable : verrou impossible.")
