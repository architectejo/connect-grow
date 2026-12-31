"""Référentiels configurables du back-office (règle 11 : jamais codés en dur).

Villes, communes, catégories et liste des produits interdits. Les autres
domaines référencent ces entités par UUID (`city_id`, `commune_id`,
`category_id`) et passent par `apps.catalog.services`.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify

from apps.common.models import BaseModel
from apps.common.utils import parse_uuid

from . import guards


def normalize_key(value: str) -> str:
    """Clé de comparaison : espaces superflus retirés et casse neutralisée (casefold).
    Traitée en Python, pas par la base : SQLite et MySQL ne comparent pas la casse
    de la même façon (et SQLite ignore la casse hors ASCII)."""
    return ' '.join((value or '').split()).casefold()


class NormalizedKeyMixin(models.Model):
    """Unicité insensible à la casse, explicite et portable SQLite/MySQL.

    Pour chaque champ listé dans `KEY_FIELDS` ({'name': 'name_key'}), `save()` calcule
    la clé normalisée stockée dans une colonne dédiée (unique, éventuellement dans la
    portée `KEY_SCOPE`), et `clean()` renvoie une erreur de formulaire lisible avant
    que la base ne la refuse (le champ clé est non éditable, donc ignoré par les
    formulaires).

    Limites connues : `QuerySet.update()` et `bulk_create()` contournent `save()` et ne
    recalculent pas les clés (passer par `save()`). Les clés ont `max_length` = 3 x celui du
    nom : `casefold()` peut allonger une chaîne (« ß » -> « ss »), au plus d'un facteur 3.
    """

    KEY_FIELDS: dict = {}
    KEY_SCOPE: tuple = ()

    class Meta:
        abstract = True

    def _compute_keys(self):
        for source, key in self.KEY_FIELDS.items():
            cleaned = ' '.join((getattr(self, source) or '').split())
            setattr(self, source, cleaned)
            setattr(self, key, normalize_key(cleaned))

    def clean(self):
        super().clean()
        self._compute_keys()
        for source, key in self.KEY_FIELDS.items():
            duplicates = type(self).objects.filter(**{key: getattr(self, key)})
            for scope_field in self.KEY_SCOPE:
                duplicates = duplicates.filter(**{scope_field: getattr(self, scope_field)})
            if duplicates.exclude(pk=self.pk).exists():
                raise ValidationError({source: "Une entrée portant ce nom existe déjà (la casse n'est pas prise en compte)."})

    def save(self, *args, **kwargs):
        self._compute_keys()
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            # Une sauvegarde partielle du nom doit emporter sa clé, sinon elle périme.
            update_fields = set(update_fields)
            for source, key in self.KEY_FIELDS.items():
                if source in update_fields:
                    update_fields.add(key)
            kwargs['update_fields'] = update_fields
        super().save(*args, **kwargs)


class SlugMixin(models.Model):
    """Génère le slug à partir du nom s'il est vide. Le slug (ASCII, minuscules) sert
    d'identifiant lisible stable ; il n'est PAS la garantie d'unicité insensible à la
    casse (c'est le rôle de NormalizedKeyMixin). S'il est déjà pris, ou si le nom ne
    donne rien de lisible (« ??? », idéogrammes), un suffixe tiré de l'UUID le rend
    unique plutôt que de provoquer une erreur d'intégrité."""

    class Meta:
        abstract = True

    def _build_slug(self):
        base = slugify(self.name)[:90] or 'sans-nom'
        taken = type(self).objects.filter(slug=base).exclude(pk=self.pk).exists()
        return f"{base}-{self.id.hex[:8]}" if taken or base == 'sans-nom' else base

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._build_slug()
        super().save(*args, **kwargs)


class CityQuerySet(models.QuerySet):
    def delete(self):
        """La suppression d'une ville emporte ses communes (ECA-08-C)."""
        guards.ensure_unused(Commune.objects.filter(city__in=self.values('pk')), guards.ACTION_DELETE_REFUSED,
                             'via=city')
        return super().delete()

    # Attributs de `QuerySet.delete` perdus par la surcharge : sans eux, `City.objects.delete()` existerait.
    delete.alters_data = True
    delete.queryset_only = True


class City(NormalizedKeyMixin, SlugMixin, BaseModel):
    KEY_FIELDS = {'name': 'name_key'}

    name = models.CharField(max_length=100, unique=True)
    name_key = models.CharField(max_length=300, unique=True, editable=False)
    slug = models.SlugField(max_length=100, unique=True, blank=True)

    objects = CityQuerySet.as_manager()

    class Meta:
        verbose_name = "Ville"
        verbose_name_plural = "Villes"
        ordering = ['name']

    def __str__(self):
        return self.name

    def delete(self, *args, **kwargs):
        guards.ensure_unused(Commune.objects.filter(city_id=self.pk), guards.ACTION_DELETE_REFUSED, 'via=city')
        return super().delete(*args, **kwargs)


class CommuneQuerySet(models.QuerySet):
    """Une commune visée par une promotion ouverte n'est ni supprimée ni déplacée (ECA-08-C)."""

    def delete(self):
        guards.ensure_unused(self, guards.ACTION_DELETE_REFUSED)
        return super().delete()

    delete.alters_data = True
    delete.queryset_only = True

    def update(self, **kwargs):
        if 'city' in kwargs or 'city_id' in kwargs:
            value = kwargs.get('city_id', kwargs.get('city'))
            # Une expression (`bulk_update`) n'est pas lisible : toutes les communes sont alors tenues pour déplacées.
            city_id = parse_uuid(getattr(value, 'pk', value))
            guards.ensure_unused(
                [commune for commune in self if city_id is None or commune.city_id != city_id],
                guards.ACTION_MOVE_REFUSED)
        return super().update(**kwargs)

    update.alters_data = True


class Commune(NormalizedKeyMixin, BaseModel):
    KEY_FIELDS = {'name': 'name_key'}
    KEY_SCOPE = ('city_id',)

    city = models.ForeignKey(City, on_delete=models.CASCADE, related_name='communes')
    name = models.CharField(max_length=100)
    name_key = models.CharField(max_length=300, editable=False)

    objects = CommuneQuerySet.as_manager()

    class Meta:
        unique_together = ('city', 'name_key')
        verbose_name = "Commune"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.city.name})"

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if update_fields is None or {'city', 'city_id'} & set(update_fields):
            stored = Commune.objects.filter(pk=self.pk).values_list('city_id', flat=True).first()
            if stored is not None and stored != parse_uuid(self.city_id):
                guards.ensure_unused([self], guards.ACTION_MOVE_REFUSED, f'from_city={stored}; to_city={self.city_id}')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        guards.ensure_unused([self], guards.ACTION_DELETE_REFUSED)
        return super().delete(*args, **kwargs)


class Category(NormalizedKeyMixin, SlugMixin, BaseModel):
    KEY_FIELDS = {'name': 'name_key'}

    name = models.CharField(max_length=100, unique=True)
    name_key = models.CharField(max_length=300, unique=True, editable=False)
    icon = models.CharField(max_length=50, help_text="Nom de l'icône Lucide (ex: shopping-bag)", blank=True)
    slug = models.SlugField(max_length=100, unique=True, blank=True)

    class Meta:
        verbose_name = "Catégorie"
        ordering = ['name']

    def __str__(self):
        return self.name


class ForbiddenItem(NormalizedKeyMixin, BaseModel):
    """CDC 2.1 / 3.11 : liste des produits et services interdits, référentiel
    consulté par la modération (médicaments, armes, contrefaçons...)."""

    KEY_FIELDS = {'keyword': 'keyword_key'}

    keyword = models.CharField(max_length=100, unique=True)
    keyword_key = models.CharField(max_length=300, unique=True, editable=False)
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name='forbidden_items',
    )
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)

    class Meta:
        ordering = ['keyword']

    def __str__(self):
        return self.keyword
