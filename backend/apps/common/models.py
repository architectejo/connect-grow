"""Briques communes à tous les domaines (ADR 0002, décision 1).

Ce module ne porte aucun modèle concret : uniquement la classe abstraite dont
héritent les modèles de domaine.
"""
import copy
import uuid
from contextvars import ContextVar

from django.db import models
from django.db.models.signals import post_delete, post_save

# Mémo des réglages lus PENDANT une requête HTTP (PERF-1) : un même singleton (réglages d'avis, de marketplace…) était
# relu plusieurs fois par requête. Actif seulement entre l'entrée et la sortie de `RequestScopedCacheMiddleware` ;
# hors requête (commandes, tests de service) chaque lecture va en base. Aucune donnée ne survit à la requête.
REQUEST_SETTINGS_CACHE = ContextVar('request_settings_cache', default=None)


class BaseModel(models.Model):
    """Clé primaire UUID v4 et horodatages de création / modification.

    Les références entre domaines se font par UUID (`<entité>_id`), jamais par
    clé étrangère (CDC v1.2 §5.4, §11.1).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class OrphanSettingsRowError(RuntimeError):
    """Écriture refusée d'une ligne de réglages dont la clé n'est pas `SINGLETON_ID` (ligne orpheline)."""


class SingletonSettingsModel(BaseModel):
    """Ligne de réglages unique, modifiable dans le back-office (règle 11).

    L'identifiant est constant (`SINGLETON_ID`) : deux créations simultanées de la ligne
    se résolvent en une seule, sans contrainte d'unicité conditionnelle (portable MySQL).
    """

    SINGLETON_ID = uuid.UUID(int=1)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        """Une CRÉATION va toujours à la ligne `SINGLETON_ID` : par le back-office (clé aléatoire par défaut), elle
        donnerait sinon une ligne orpheline, jamais lue par `get_solo` ; une seconde création lève `IntegrityError`
        (l'admin n'offre l'ajout que si la ligne manque). Une ligne orpheline déjà en base n'est JAMAIS enregistrée :
        la rediriger écraserait la ligne effective sans trace ni crochet du modèle (`OrphanSettingsRowError`)."""
        if self._state.adding:
            self.pk = self.SINGLETON_ID
        elif self.pk != self.SINGLETON_ID:
            raise OrphanSettingsRowError(
                f"Ligne de réglages orpheline ({self._meta.label}, {self.pk}) : lancer "
                "`python manage.py repair_singleton_settings`.")
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        memo = REQUEST_SETTINGS_CACHE.get()
        if memo is not None and cls in memo:
            return copy.copy(memo[cls])
        obj, _ = cls.objects.get_or_create(pk=cls.SINGLETON_ID)
        if memo is not None:
            memo[cls] = obj
            return copy.copy(obj)
        return obj


def _forget_settings(sender, **kwargs):
    """Une écriture invalide le mémo de la requête en cours (relecture fraîche ensuite)."""
    memo = REQUEST_SETTINGS_CACHE.get()
    if memo and isinstance(sender, type) and issubclass(sender, SingletonSettingsModel):
        memo.pop(sender, None)


post_save.connect(_forget_settings, dispatch_uid='common.forget_settings_save')
post_delete.connect(_forget_settings, dispatch_uid='common.forget_settings_delete')
