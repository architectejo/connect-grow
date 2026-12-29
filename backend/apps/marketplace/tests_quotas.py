"""Quota d'offres actives `CAP-PUB-LISTING` (ECA-03 Q2, ADR 0012 ; plan ECA-03 §4.1, §5, §6, §7, §11).

- accroissements contrôlés : création, renouvellement d'une offre non active, reprise après pause, restauration d'une
  offre active ; refus 403 `DENY_ENTITLEMENT` (corps unique de `platform_core.quotas`), rien d'écrit ;
- décroissements jamais bloqués (pause, vente, corbeille, suppression) ; levée de masquage et back-office exempts ;
  PATCH ne touche jamais au cycle de vie ;
- quota par contexte vendeur ; plan acheté par une organisation sans effet ailleurs ; expiration du droit sans rien
  retirer ;
- ordre : un refus de permission (ou de restriction, de modération) passe toujours avant le quota ;
- concurrence réelle sur une base SQLite FICHIER (N créations simultanées sur la dernière place) ;
- journal `ENTITLEMENT_LIMIT_REACHED` hors transaction annulée, une trace par fenêtre, sans donnée personnelle.

La limite gratuite semée (10, provisoire) est abaissée à 2 dans la base de test pour garder les tests rapides : la
chaîne réelle est exercée (résolveur de `payments`, lignes de limite, interrupteur).
"""
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import uuid
from contextlib import contextmanager
from datetime import timedelta
from unittest import mock

from django.contrib import admin as django_admin
from django.core.cache import cache
from django.db import connection, connections
from django.test import RequestFactory, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.catalog.models import Category, City, Commune
from apps.common.contexts import ContextDenied
from apps.common.factories import make_test_image
from apps.common.testing_clock import OrderedClockMixin
from apps.identity import services as identity_services
from apps.identity.models import Membership, Organization, User
from apps.identity.testing import make_suspended
from apps.moderation.models import AuditLog, Sanction
from apps.payments import plans_services
from apps.payments.models import Entitlement, EntitlementsSettings, ProductVersionCapability
from apps.payments.tests_plans import PlanBase
from apps.payments.tests_support import ctx_header as payments_ctx_header
from apps.platform_core import quotas
from apps.platform_core.testing import quota_resolver

from . import services
from .models import Offer, SellerQuotaLock
from .tests_contexts import ANALYST, EDITOR, ContextBase, ctx_header

CAP = 'CAP-PUB-LISTING'
GENERIC = "La limite incluse dans votre formule est atteinte pour cette action."
LIMIT_REACHED = 'ENTITLEMENT_LIMIT_REACHED'
SUMMARY = '/api/v1/entitlements/summary/'
LOCMEM = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'marketplace-quota-tests'},
    'shared': {'BACKEND': 'django.core.cache.backends.dummy.DummyCache'},
}


def set_free_listing_limit(limit):
    """Abaisse la limite d'offres actives du socle gratuit (back-office simulé, règle 11)."""
    updated = ProductVersionCapability.objects.filter(
        version__product__code='FREE', capability__code=CAP,
    ).update(limit_int=limit, unlimited=False)
    assert updated == 1, "ligne CAP-PUB-LISTING du socle gratuit introuvable"


def past(days=1):
    return timezone.now() - timedelta(days=days)


class QuotaBase(ContextBase):
    LIMIT = 2

    def setUp(self):
        super().setUp()
        cache.clear()
        set_free_listing_limit(self.LIMIT)

    def fill(self, count=None, **kwargs):
        """Offres actives insérées directement (hors service, donc hors quota)."""
        return [self.make_offer(**kwargs) for _ in range(self.LIMIT if count is None else count)]

    def act(self, user, name, offer, method='post', **kwargs):
        self.client.force_authenticate(user)
        return getattr(self.client, method)(reverse(name, args=[offer.id]), **kwargs)

    def used(self, context_type='USER', context_id=None):
        return services.count_active_offers(context_type, context_id or self.seller.pk)

    def offer_data(self, **overrides):
        data = dict(
            category_id=self.category.id, commune_id=self.commune.id, title='Une offre publiée par le service',
            description='Description suffisamment longue pour passer la validation du CDC.', price=100,
            main_image=make_test_image(),
        )
        data.update(overrides)
        return data

    def assert_denied(self, response, used, limit=None):
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(response.json(), {
            'detail': GENERIC, 'code': 'DENY_ENTITLEMENT',
            'entitlement': {
                'capability': CAP, 'reason': 'limit_reached', 'limit': self.LIMIT if limit is None else limit,
                'used': used, 'upgrade_available': True,
            },
        })


# --- Points d'accroissement et de décroissement ---------------------------------------------------------------------

class ListingQuotaTests(QuotaBase):
    def test_creation_is_refused_at_the_limit_and_nothing_is_written(self):
        self.fill(self.LIMIT - 1)
        self.assertEqual(self.create(self.seller).status_code, 201)
        response = self.create(self.seller, title='Une offre de trop pour la formule')
        self.assert_denied(response, used=self.LIMIT)
        self.assertFalse(any(char.isdigit() for char in response.json()['detail']))  # chiffres : bloc `entitlement`
        self.assertEqual(Offer.objects.count(), self.LIMIT)
        self.assertFalse(Offer.objects.filter(title='Une offre de trop pour la formule').exists())
        self.assertEqual(AuditLog.objects.filter(action='OFFER_CREATED').count(), 1)  # transaction annulée

    def test_renewing_an_expired_offer_is_refused_at_the_limit(self):
        self.fill()
        deadline = past()
        expired = self.make_offer(status=Offer.STATUS_EXPIRED, is_active=False, expires_at=deadline)
        self.assert_denied(self.act(self.seller, 'offer-renew', expired), used=self.LIMIT)
        expired.refresh_from_db()
        self.assertEqual((expired.status, expired.is_active, expired.expires_at), (Offer.STATUS_EXPIRED, False, deadline))
        self.assertFalse(AuditLog.objects.filter(action='OFFER_RENEWED').exists())

    def test_renewing_an_expired_offer_passes_when_a_place_is_free(self):
        self.fill(self.LIMIT - 1)
        expired = self.make_offer(status=Offer.STATUS_EXPIRED, is_active=False, expires_at=past())
        response = self.act(self.seller, 'offer-renew', expired)
        self.assertEqual(response.status_code, 200, response.content)
        expired.refresh_from_db()
        self.assertEqual((expired.status, expired.is_active), (Offer.STATUS_ACTIVE, True))
        self.assertEqual(self.used(), self.LIMIT)

    def test_renewing_an_active_offer_passes_even_above_the_limit(self):
        offers = self.fill(self.LIMIT + 1)  # au-delà de la limite (baisse de plan)
        before = offers[0].expires_at
        response = self.act(self.seller, 'offer-renew', offers[0])
        self.assertEqual(response.status_code, 200, response.content)
        offers[0].refresh_from_db()
        self.assertGreater(offers[0].expires_at, before)
        self.assertEqual(self.used(), self.LIMIT + 1)

    def test_resuming_a_paused_offer_is_refused_at_the_limit(self):
        self.fill()
        paused = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False)
        self.assert_denied(self.act(self.seller, 'offer-unpause', paused), used=self.LIMIT)
        paused.refresh_from_db()
        self.assertEqual((paused.status, paused.is_active), (Offer.STATUS_PAUSED, False))

    def test_resuming_an_elapsed_paused_offer_still_answers_expired(self):
        # Aucune remise en ligne (l'offre est échue) : pas d'accroissement, donc pas de quota.
        self.fill()
        paused = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False, expires_at=past())
        response = self.act(self.seller, 'offer-unpause', paused)
        self.assertEqual((response.status_code, response.json()['status']), (400, Offer.STATUS_EXPIRED))

    def test_restoring_an_active_offer_from_the_trash_is_refused_at_the_limit(self):
        self.fill()
        trashed = self.make_offer(is_deleted=True, deleted_at=timezone.now())
        self.assert_denied(self.act(self.seller, 'offer-restore', trashed), used=self.LIMIT)
        trashed.refresh_from_db()
        self.assertTrue(trashed.is_deleted)

    def test_restoring_an_offline_offer_passes_at_the_limit(self):
        self.fill()
        trashed = self.make_offer(
            status=Offer.STATUS_PAUSED, is_active=False, is_deleted=True, deleted_at=timezone.now(),
        )
        self.assertEqual(self.act(self.seller, 'offer-restore', trashed).status_code, 200)
        trashed.refresh_from_db()
        self.assertFalse(trashed.is_deleted)
        self.assertEqual(self.used(), self.LIMIT)

    def test_pause_sale_trash_and_deletion_each_free_a_place(self):
        self.fill()
        for name, method in (
            ('offer-pause', 'post'), ('offer-mark-sold', 'post'), ('offer-soft-delete', 'post'),
            ('offer-hard-delete', 'delete'), ('offer-detail', 'delete'),
        ):
            with self.subTest(action=name):
                self.assert_denied(self.create(self.seller), used=self.LIMIT)
                victim = Offer.objects.filter(seller_context_id=self.seller.pk, is_active=True, is_deleted=False).first()
                response = self.act(self.seller, name, victim, method=method)
                self.assertIn(response.status_code, (200, 204), response.content)
                self.assertEqual(self.create(self.seller).status_code, 201)  # la place libérée est reprise
                self.assertEqual(self.used(), self.LIMIT)

    def test_decreases_edits_and_deletions_are_never_blocked_above_the_limit(self):
        offers = self.fill(self.LIMIT + 4)
        for offer, (name, method, kwargs) in zip(offers, (
            ('offer-pause', 'post', {}), ('offer-mark-sold', 'post', {}), ('offer-soft-delete', 'post', {}),
            ('offer-hard-delete', 'delete', {}), ('offer-detail', 'delete', {}),
            ('offer-detail', 'patch', {'data': {'title': 'Titre modifié au-delà de la limite'}, 'format': 'json'}),
        )):
            with self.subTest(action=name, method=method):
                response = self.act(self.seller, name, offer, method=method, **kwargs)
                self.assertIn(response.status_code, (200, 204), response.content)
        self.assertFalse(AuditLog.objects.filter(action=LIMIT_REACHED).exists())

    def test_lifting_a_moderation_hiding_is_exempt(self):
        self.fill()
        hidden = self.make_offer()
        moderator = User.objects.create_user(
            email='moderateur@example.com', password='x', full_name='Modérateur', is_staff=True,
        )
        sanction = Sanction.objects.create(
            user=self.seller, sanction_type=Sanction.TYPE_MASQUAGE_ANNONCE, reason='Vérification.',
            related_offer_id=hidden.id, issued_by=moderator,
        )
        sanction.apply()
        self.assertEqual(self.used(), self.LIMIT)
        sanction.lift()  # ADR 0012 D5 : le vendeur n'y est pour rien
        hidden.refresh_from_db()
        self.assertTrue(hidden.is_active)
        self.assertEqual(self.used(), self.LIMIT + 1)  # au-delà de la limite, permis
        self.assertFalse(AuditLog.objects.filter(action=LIMIT_REACHED).exists())

    def test_staff_back_office_changes_are_exempt(self):
        self.fill()
        paused = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False)
        staff = User.objects.create_user(
            email='staff@example.com', password='x', full_name='Personnel', is_staff=True, is_superuser=True,
        )
        request = RequestFactory().post('/admin/')
        request.user = staff
        paused.status, paused.is_active = Offer.STATUS_ACTIVE, True
        django_admin.site._registry[Offer].save_model(request, paused, mock.Mock(changed_data=['status']), True)
        self.assertEqual(self.used(), self.LIMIT + 1)
        self.assertTrue(AuditLog.objects.filter(action='OFFER_ADMIN_UPDATED', target_id=paused.pk).exists())

    def test_patch_never_changes_the_lifecycle(self):
        self.fill()
        paused = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False)
        trashed = self.make_offer(is_deleted=True, deleted_at=timezone.now())
        body = {
            'status': Offer.STATUS_ACTIVE, 'is_active': True, 'is_deleted': False, 'is_hidden_by_moderation': False,
            'title': 'Titre modifié au-delà de la limite',
        }
        for offer in (paused, trashed):
            with self.subTest(offer=offer.pk):
                response = self.act(self.seller, 'offer-detail', offer, method='patch', data=body, format='json')
                self.assertEqual(response.status_code, 200, response.content)
        paused.refresh_from_db()
        trashed.refresh_from_db()
        self.assertEqual((paused.status, paused.is_active, paused.title),
                         (Offer.STATUS_PAUSED, False, 'Titre modifié au-delà de la limite'))
        self.assertTrue(trashed.is_deleted)
        self.assertEqual(self.used(), self.LIMIT)

    def test_the_update_service_ignores_lifecycle_fields(self):
        paused = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False)
        services.update_offer(paused, actor=self.seller, changes={
            'status': Offer.STATUS_ACTIVE, 'is_active': True, 'is_deleted': True, 'price': 7,
        })
        paused.refresh_from_db()
        self.assertEqual((paused.status, paused.is_active, paused.is_deleted, paused.price),
                         (Offer.STATUS_PAUSED, False, False, 7))

    def test_an_update_from_a_stale_instance_never_brings_a_paused_offer_back(self):
        offer = self.make_offer()
        stale = Offer.objects.get(pk=offer.pk)  # lue avant la pause (requête concurrente)
        services.pause_offer(offer, actor=self.seller)
        services.update_offer(stale, actor=self.seller, changes={'price': 12})
        offer.refresh_from_db()
        self.assertEqual((offer.status, offer.is_active, offer.price), (Offer.STATUS_PAUSED, False, 12))

    def test_the_creation_service_refuses_an_imposed_lifecycle(self):
        for field, value in (('is_active', False), ('status', Offer.STATUS_PAUSED), ('is_deleted', True),
                             ('is_hidden_by_moderation', False)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                services.create_offer(
                    actor=self.seller, context_type='USER', context_id=self.seller.pk,
                    data=self.offer_data(**{field: value}),
                )
        self.assertEqual(Offer.objects.count(), 0)


    def test_updating_an_offer_deleted_meanwhile_answers_404(self):
        offer = self.make_offer()
        stale = Offer.objects.get(pk=offer.pk)
        Offer.objects.filter(pk=offer.pk).delete()
        with self.assertRaises(NotFound):
            services.update_offer(stale, actor=self.seller, changes={'price': 12})
        self.assertFalse(AuditLog.objects.filter(action='OFFER_UPDATED').exists())

    def test_resuming_an_elapsed_offer_that_was_still_active_frees_its_place(self):
        # Offre encore active mais échue (le cron d'expiration n'est pas passé) : la reprise la marque expirée ET hors
        # ligne, sinon elle occuperait une place sans fin.
        self.fill(self.LIMIT - 1)
        elapsed = self.make_offer(expires_at=past())
        self.assertEqual(self.used(), self.LIMIT)
        response = self.act(self.seller, 'offer-unpause', elapsed)
        self.assertEqual((response.status_code, response.json()['status']), (400, Offer.STATUS_EXPIRED))
        elapsed.refresh_from_db()
        self.assertEqual((elapsed.status, elapsed.is_active), (Offer.STATUS_EXPIRED, False))
        self.assertEqual(self.used(), self.LIMIT - 1)
        self.assertEqual(self.create(self.seller).status_code, 201)


class StaleInstanceTests(QuotaBase):
    """L'état du cycle de vie est relu SOUS le verrou (`_reload_lifecycle`) : une instance lue avant une pause ou une
    reprise concurrente ne fausse jamais le nombre de places ajoutées."""

    def test_renewing_from_a_stale_active_instance_is_refused_once_the_offer_was_paused(self):
        self.fill(self.LIMIT - 1)
        offer = self.make_offer()
        stale = Offer.objects.get(pk=offer.pk)  # lue active
        services.pause_offer(Offer.objects.get(pk=offer.pk), actor=self.seller)
        self.make_offer()  # la place libérée est reprise
        self.assertEqual(self.used(), self.LIMIT)
        with self.assertRaises(quotas.EntitlementDenied):
            services.renew_offer(stale, actor=self.seller)
        self.assertEqual(self.used(), self.LIMIT)
        offer.refresh_from_db()
        self.assertEqual((offer.status, offer.is_active), (Offer.STATUS_PAUSED, False))

    def test_restoring_from_a_stale_paused_instance_is_refused_once_the_offer_was_resumed(self):
        offer = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False, is_deleted=True,
                                deleted_at=timezone.now())
        stale = Offer.objects.get(pk=offer.pk)  # lue en pause et en corbeille
        services.unpause_offer(Offer.objects.get(pk=offer.pk), actor=self.seller)  # active, toujours en corbeille
        self.fill()  # toutes les places prises
        with self.assertRaises(quotas.EntitlementDenied):
            services.restore_from_trash(stale, actor=self.seller)
        self.assertEqual(self.used(), self.LIMIT)
        offer.refresh_from_db()
        self.assertTrue(offer.is_deleted)


class SellerQuotaLockTests(QuotaBase):
    def test_lock_then_authorization_then_quota(self):
        calls = []

        def spy(name, real):
            def wrapper(*args, **kwargs):
                calls.append(name)
                return real(*args, **kwargs)
            return wrapper

        expired = self.make_offer(status=Offer.STATUS_EXPIRED, is_active=False, expires_at=past())
        with mock.patch.object(services, 'lock_row', spy('lock', services.lock_row)), \
                mock.patch.object(identity_services, 'authorize_on', spy('authorize', identity_services.authorize_on)), \
                mock.patch.object(quotas, 'ensure_room', spy('quota', quotas.ensure_room)):
            services.create_offer(actor=self.seller, context_type='USER', context_id=self.seller.pk,
                                  data=self.offer_data())
            self.assertEqual(calls, ['lock', 'authorize', 'quota'])
            calls.clear()
            services.renew_offer(expired, actor=self.seller)
            self.assertEqual(calls, ['lock', 'authorize', 'quota'])

    def test_one_lock_row_per_seller_context(self):
        self.join(self.seller, role='OWNER')
        for headers in ({}, {}, ctx_header('ORGANIZATION', self.org.pk)):
            self.assertEqual(self.create(self.seller, headers).status_code, 201)
        locks = SellerQuotaLock.objects.order_by('seller_context_type')
        self.assertEqual([(lock.seller_context_type, lock.seller_context_id, lock.lock_seq) for lock in locks],
                         [('ORGANIZATION', self.org.pk, 1), ('USER', self.seller.pk, 2)])

    def test_purging_a_seller_context_removes_its_lock(self):
        gone = uuid.uuid4()
        SellerQuotaLock.objects.create(seller_context_type='USER', seller_context_id=gone)
        services.purge_seller_context('USER', gone)
        self.assertFalse(SellerQuotaLock.objects.filter(seller_context_id=gone).exists())


# --- Contextes ------------------------------------------------------------------------------------------------------

class QuotaContextTests(QuotaBase):
    def test_each_seller_context_has_its_own_quota(self):
        self.join(self.seller, role='OWNER')
        organization = ctx_header('ORGANIZATION', self.org.pk)
        self.fill(seller_context_type='ORGANIZATION', seller_context_id=self.org.pk, created_by=self.seller)
        self.assert_denied(self.create(self.seller, organization), used=self.LIMIT)
        self.assertEqual(self.create(self.seller).status_code, 201)  # le contexte personnel a sa propre limite
        self.fill(self.LIMIT - 1)
        self.assert_denied(self.create(self.seller), used=self.LIMIT)
        profile = self.provider()
        self.assertEqual(self.create(self.seller, ctx_header('PROVIDER', profile.pk)).status_code, 201)
        self.assertEqual(self.used('ORGANIZATION', self.org.pk), self.LIMIT)


# --- Ordre : permission, restriction, modération, puis quota ------------------------------------------------------

class QuotaOrderTests(QuotaBase):
    def setUp(self):
        super().setUp()
        self.analyst = self.member
        self.join(self.analyst, role=ANALYST)
        self.editor = User.objects.create_user(email='editor@example.com', password='x', full_name='Éditeur')
        self.join(self.editor, role=EDITOR)
        self.fill(seller_context_type='ORGANIZATION', seller_context_id=self.org.pk)  # organisation pleine
        self.expired = self.org_offer(status=Offer.STATUS_EXPIRED, is_active=False, expires_at=past())
        self.paused = self.org_offer(status=Offer.STATUS_PAUSED, is_active=False)
        self.trashed = self.org_offer(is_deleted=True, deleted_at=timezone.now())
        self.headers = ctx_header('ORGANIZATION', self.org.pk)
        self.points = (('offer-renew', self.expired), ('offer-unpause', self.paused), ('offer-restore', self.trashed))

    def test_the_editor_reaches_the_quota_refusal_at_every_entry_point(self):
        self.assert_denied(self.create(self.editor, self.headers), used=self.LIMIT)
        for name, offer in self.points:
            with self.subTest(action=name):
                self.assert_denied(self.act(self.editor, name, offer), used=self.LIMIT)

    def test_without_the_capability_the_permission_refusal_comes_first(self):
        responses = [('create', self.create(self.analyst, self.headers))]
        responses += [(name, self.act(self.analyst, name, offer)) for name, offer in self.points]
        for name, response in responses:
            with self.subTest(action=name):
                self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'))
                self.assertNotIn('entitlement', response.json())

    def test_a_stranger_gets_the_relation_refusal_or_the_uniform_404(self):
        create = self.create(self.buyer, self.headers)
        self.assertEqual(create.status_code, 403)
        self.assertNotEqual(create.json()['code'], 'DENY_ENTITLEMENT')
        for name, offer in self.points:
            with self.subTest(action=name):
                self.assertEqual(self.act(self.buyer, name, offer).status_code, 404)

    def test_the_services_authorize_again_before_the_quota(self):
        # Rôle insuffisant au moment de l'écriture (révocation entre la vue et le service) : refus de permission.
        calls = (
            ('create_offer', lambda: services.create_offer(
                actor=self.analyst, context_type='ORGANIZATION', context_id=self.org.pk, data=self.offer_data())),
            ('renew_offer', lambda: services.renew_offer(self.expired, actor=self.analyst)),
            ('unpause_offer', lambda: services.unpause_offer(self.paused, actor=self.analyst)),
            ('restore_from_trash', lambda: services.restore_from_trash(self.trashed, actor=self.analyst)),
        )
        for name, call in calls:
            with self.subTest(service=name), self.assertRaises(ContextDenied) as raised:
                call()
            self.assertEqual(raised.exception.get_codes(), 'DENY_PERMISSION')
        self.assertFalse(AuditLog.objects.filter(action=LIMIT_REACHED).exists())

    def test_a_publication_restriction_keeps_its_own_refusal(self):
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        responses = [('create', self.create(self.editor, self.headers))]
        responses += [(name, self.act(self.editor, name, offer)) for name, offer in self.points[:2]]
        for name, response in responses:
            with self.subTest(action=name):
                self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_RESTRICTION'))

    def test_a_hidden_offer_keeps_its_moderation_refusal(self):
        hidden = self.org_offer(status=Offer.STATUS_ACTIVE, is_active=False, is_hidden_by_moderation=True)
        for name in ('offer-renew', 'offer-unpause'):
            with self.subTest(action=name):
                response = self.act(self.editor, name, hidden)
                self.assertEqual(response.status_code, 403)
                self.assertIn('modération', response.json()['error'])


# --- Journal ENTITLEMENT_LIMIT_REACHED et interrupteur ------------------------------------------------------------

@contextmanager
def clock_shift(seconds):
    """Avance l'horloge du cache mémoire (expiration des clés) sans toucher au reste."""
    real = time.time()
    with mock.patch('django.core.cache.backends.locmem.time') as fake:
        fake.time.return_value = real + seconds
        yield


@override_settings(CACHES=LOCMEM)
class LimitReachedAuditTests(QuotaBase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def entries(self):
        return AuditLog.objects.filter(action=LIMIT_REACHED)

    def test_a_refusal_is_journaled_despite_the_rollback(self):
        self.fill()
        self.assert_denied(self.create(self.seller), used=self.LIMIT)
        entry = self.entries().get()
        self.assertEqual(entry.details, 'capability=CAP-PUB-LISTING; limit=2; used=2; operation=create_offer')
        self.assertEqual((entry.context_type, entry.context_id, entry.actor_id), ('USER', self.seller.pk, self.seller.pk))
        self.assertEqual((entry.target_type, entry.target_id), ('', None))  # aucune offre n'a été créée
        self.assertEqual(Offer.objects.count(), self.LIMIT)

    def test_one_trace_per_holder_and_capability_per_ten_minute_window(self):
        self.fill()
        paused = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False)
        self.assert_denied(self.create(self.seller), used=self.LIMIT)
        self.assert_denied(self.act(self.seller, 'offer-unpause', paused), used=self.LIMIT)
        self.assert_denied(self.create(self.seller), used=self.LIMIT)
        self.assertEqual(self.entries().count(), 1)
        with clock_shift(9 * 60):
            self.assert_denied(self.act(self.seller, 'offer-unpause', paused), used=self.LIMIT)
        self.assertEqual(self.entries().count(), 1)
        with clock_shift(quotas.LIMIT_REACHED_AUDIT_WINDOW + 1):
            self.assert_denied(self.act(self.seller, 'offer-unpause', paused), used=self.LIMIT)
        self.assertEqual(self.entries().count(), 2)
        latest = self.entries().get(details__endswith='operation=unpause_offer')
        self.assertEqual((latest.target_type, latest.target_id), ('offer', paused.pk))

    def test_each_holder_has_its_own_window(self):
        self.join(self.seller, role='OWNER')
        self.fill()
        self.fill(seller_context_type='ORGANIZATION', seller_context_id=self.org.pk)
        self.assert_denied(self.create(self.seller), used=self.LIMIT)
        self.assert_denied(self.create(self.seller, ctx_header('ORGANIZATION', self.org.pk)), used=self.LIMIT)
        self.assertEqual(sorted(self.entries().values_list('context_type', flat=True)), ['ORGANIZATION', 'USER'])

    def test_the_trace_holds_no_personal_data(self):
        User.objects.filter(pk=self.seller.pk).update(phone='+243812345678', full_name='Nom Très Personnel')
        self.fill(title='Titre très personnel du vendeur')
        expired = self.make_offer(status=Offer.STATUS_EXPIRED, is_active=False, expires_at=past(),
                                  title='Titre très personnel du vendeur', price=4321)
        self.assert_denied(self.act(self.seller, 'offer-renew', expired), used=self.LIMIT)
        details = self.entries().get().details
        self.assertEqual(details, 'capability=CAP-PUB-LISTING; limit=2; used=2; operation=renew_offer')
        for secret in ('seller@example.com', '812345678', 'Personnel', 'Titre', '4321', str(self.seller.pk)):
            self.assertNotIn(secret, details)

    def test_switching_quotas_off_lets_every_increase_through(self):
        EntitlementsSettings.objects.update_or_create(
            pk=EntitlementsSettings.SINGLETON_ID, defaults={'enforce_quotas': False},
        )
        self.fill()
        self.assertEqual(self.create(self.seller).status_code, 201)
        expired = self.make_offer(status=Offer.STATUS_EXPIRED, is_active=False, expires_at=past())
        paused = self.make_offer(status=Offer.STATUS_PAUSED, is_active=False)
        trashed = self.make_offer(is_deleted=True, deleted_at=timezone.now())
        for name, offer in (('offer-renew', expired), ('offer-unpause', paused), ('offer-restore', trashed)):
            with self.subTest(action=name):
                self.assertEqual(self.act(self.seller, name, offer).status_code, 200)
        self.assertEqual(self.used(), self.LIMIT + 4)
        self.assertFalse(self.entries().exists())


# --- Plans : achat, expiration, récapitulatif ---------------------------------------------------------------------

class QuotaPlanTests(OrderedClockMixin, PlanBase):
    LIMIT = 2

    def setUp(self):
        super().setUp()
        set_free_listing_limit(self.LIMIT)
        self.headers = payments_ctx_header('ORGANIZATION', self.org.pk)

    def create_in(self, headers=None, **overrides):
        return self.client_for(self.owner).post(
            reverse('offer-list'), self.offer_payload(**overrides), **(self.headers if headers is None else headers),
        )

    def fill_org(self, count, organization=None):
        for _ in range(count):
            self.make_offer(seller_context_type='ORGANIZATION', seller_context_id=(organization or self.org).pk,
                            created_by=self.owner)

    def listing_summary(self):
        body = self.client_for(self.owner).get(SUMMARY, **self.headers).json()
        return next(item for item in body['capabilities'] if item['code'] == CAP)

    def test_a_confirmed_purchase_raises_the_limit_at_once(self):
        self.fill_org(self.LIMIT)
        self.assertEqual(self.create_in().json()['code'], 'DENY_ENTITLEMENT')
        response = self.buy()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.create_in().status_code, 403)  # règle 7 : rien avant le webhook signé
        self.deliver_all()
        self.assertEqual(self.create_in().status_code, 201)
        summary = self.listing_summary()
        self.assertEqual((summary['limit'], summary['used'], summary['over_limit']), (50, self.LIMIT + 1, False))

    def test_a_plan_bought_by_the_organization_benefits_no_other_context(self):
        self.pay_and_activate()
        for _ in range(self.LIMIT):
            self.make_offer(owner=self.owner)
        personal = self.create_in(headers={})
        self.assertEqual((personal.status_code, personal.json()['entitlement']['limit']), (403, self.LIMIT))
        other = Organization.objects.create(name='Autre atelier', org_type='ENTREPRISE')
        Membership.objects.create(organization=other, user=self.owner, role='OWNER')
        self.fill_org(self.LIMIT, organization=other)
        response = self.create_in(headers=payments_ctx_header('ORGANIZATION', other.pk))
        self.assertEqual((response.status_code, response.json()['entitlement']['limit']), (403, self.LIMIT))
        self.assertEqual(self.create_in().status_code, 201)  # l'organisation qui a payé, elle, en profite

    def test_expiry_lowers_the_limit_without_removing_or_hiding_anything(self):
        self.pay_and_activate()
        for index in range(self.LIMIT + 2):
            self.assertEqual(self.create_in(title=f'Offre permise par le plan {index}').status_code, 201)
        Entitlement.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
        self.assertEqual(plans_services.expire_entitlements()['expired'], 1)
        offers = Offer.objects.filter(seller_context_type='ORGANIZATION', seller_context_id=self.org.pk)
        self.assertEqual(offers.filter(is_active=True, is_deleted=False, is_hidden_by_moderation=False,
                                       status=Offer.STATUS_ACTIVE).count(), self.LIMIT + 2)
        summary = self.listing_summary()
        self.assertEqual((summary['limit'], summary['used'], summary['over_limit']),
                         (self.LIMIT, self.LIMIT + 2, True))
        refused = self.create_in()
        self.assertEqual((refused.status_code, refused.json()['entitlement']['used']), (403, self.LIMIT + 2))
        first, second = offers.order_by('created_at')[:2]
        owner = self.client_for(self.owner)
        edit = owner.patch(reverse('offer-detail', args=[first.id]), {'title': 'Titre modifié après expiration'},
                           format='json')
        self.assertEqual(edit.status_code, 200, edit.content)
        self.assertEqual(owner.delete(reverse('offer-detail', args=[second.id])).status_code, 204)
        self.assertEqual(self.create_in().status_code, 403)  # 3 actives pour 2 : toujours au-delà


# --- Concurrence réelle (SQLite fichier) --------------------------------------------------------------------------

class FileDatabaseTestCase(TransactionTestCase):
    """`TransactionTestCase` dont l'alias `default` pointe, le temps de la classe, sur une COPIE FICHIER de la base de
    test (même schéma, copiée par l'API de sauvegarde de SQLite). La base mémoire des tests est en « cache partagé » :
    ses verrous de table échouent aussitôt au lieu d'attendre, elle ne reproduit pas le verrouillage du fichier utilisé
    en réalité. Chaque fil ouvre sa propre connexion au fichier (attente de verrou : 30 s)."""

    @classmethod
    def setUpClass(cls):
        cls._file_dir = tempfile.mkdtemp(prefix='connecteplus-quota-')
        path = os.path.join(cls._file_dir, 'quota.sqlite3')
        memory = connections['default']
        memory.ensure_connection()
        copy = sqlite3.connect(path)
        try:
            memory.connection.backup(copy)
        finally:
            copy.close()
        cls._memory = (memory, connections.settings['default'])
        file_settings = dict(connections.settings['default'], NAME=path)
        file_settings['OPTIONS'] = {**file_settings.get('OPTIONS', {}), 'timeout': 30}
        connections.settings['default'] = file_settings
        connections['default'] = connections.create_connection('default')
        try:
            super().setUpClass()
        except Exception:
            cls._restore_memory()
            raise

    @classmethod
    def tearDownClass(cls):
        try:
            super().tearDownClass()
        finally:
            cls._restore_memory()

    @classmethod
    def _restore_memory(cls):
        connections['default'].close()
        memory, memory_settings = cls._memory
        connections.settings['default'] = memory_settings
        connections['default'] = memory
        shutil.rmtree(cls._file_dir, ignore_errors=True)


@unittest.skipUnless(connection.vendor == 'sqlite', "copie fichier d'une base de test SQLite")
@override_settings(CACHES=LOCMEM)
class ListingQuotaConcurrencyTests(FileDatabaseTestCase):
    LIMIT = 3
    WORKERS = 5

    def setUp(self):
        cache.clear()
        self.assertTrue(connections['default'].settings_dict['NAME'].endswith('quota.sqlite3'))  # bien le fichier
        city = City.objects.create(name='Kinshasa')
        self.commune = Commune.objects.create(city=city, name='Gombe')
        self.category = Category.objects.create(name='Électronique', slug='electronique')
        self.seller = User.objects.create_user(email='seller@example.com', password='x', full_name='Vendeur')

    def data(self, title):
        return dict(
            category_id=self.category.id, commune_id=self.commune.id, title=title,
            description='Description suffisamment longue pour passer la validation du CDC.', price=100,
            main_image=make_test_image(),
        )

    def create(self, title):
        return services.create_offer(
            actor=self.seller, context_type='USER', context_id=self.seller.pk, data=self.data(title),
        )

    def race(self, limit, prefill):
        """`prefill` créations en série, puis `WORKERS` créations simultanées ; renvoie les issues des fils."""
        real_count = services.count_active_offers

        def slow_count(*args, **kwargs):
            value = real_count(*args, **kwargs)
            time.sleep(0.05)  # élargit la fenêtre de course entre le comptage et l'écriture
            return value

        results, barrier = [], threading.Barrier(self.WORKERS)

        def work(number):
            try:
                barrier.wait(timeout=10)
                self.create(f'Offre simultanée numéro {number}')
                results.append('created')
            except quotas.EntitlementDenied:
                results.append('denied')
            except Exception as exc:  # noqa: BLE001 - remonté par l'assertion
                results.append(repr(exc))
            finally:
                connections.close_all()

        resolved = quotas.Limit(limit=limit)
        with quota_resolver(lambda holder_type, holder_id, capability: resolved if capability == CAP else None):
            for number in range(prefill):
                self.create(f'Offre déjà en ligne numéro {number}')
            with mock.patch.object(services, 'count_active_offers', slow_count):
                threads = [threading.Thread(target=work, args=(n,)) for n in range(self.WORKERS)]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join(timeout=120)
        self.assertFalse(any(thread.is_alive() for thread in threads), "fils bloqués")
        return results

    def test_simultaneous_creations_on_the_last_place_let_exactly_one_through(self):
        results = self.race(self.LIMIT, prefill=self.LIMIT - 1)  # la ligne du verrou existe déjà
        self.assertEqual(sorted(results), ['created'] + ['denied'] * (self.WORKERS - 1))
        self.assertEqual(services.count_active_offers('USER', self.seller.pk), self.LIMIT)
        self.assertEqual(Offer.objects.count(), self.LIMIT)
        # Une seule ligne de verrou ; les incréments des transactions refusées sont annulés avec elles.
        self.assertEqual(SellerQuotaLock.objects.get().lock_seq, self.LIMIT)
        # Refus journalisé malgré l'annulation des transactions (validées pour de bon ici), une seule fois.
        entry = AuditLog.objects.get(action=LIMIT_REACHED)
        self.assertEqual(entry.details, f'capability={CAP}; limit={self.LIMIT}; used={self.LIMIT}; operation=create_offer')

    def test_first_ever_simultaneous_creations_share_one_lock_row_without_error(self):
        # Aucune ligne de verrou au départ : tous les fils la créent en même temps (jamais « database is locked »).
        self.assertFalse(SellerQuotaLock.objects.exists())
        real_save = SellerQuotaLock.save

        def slow_save(lock, *args, **kwargs):
            time.sleep(0.1)  # tous les fils ont lu « absente » avant la première insertion
            return real_save(lock, *args, **kwargs)

        with mock.patch.object(SellerQuotaLock, 'save', slow_save):
            results = self.race(1, prefill=0)
        self.assertEqual(sorted(results), ['created'] + ['denied'] * (self.WORKERS - 1))
        self.assertEqual(Offer.objects.count(), 1)
        lock = SellerQuotaLock.objects.get()
        self.assertEqual((lock.seller_context_type, lock.seller_context_id, lock.lock_seq), ('USER', self.seller.pk, 1))
