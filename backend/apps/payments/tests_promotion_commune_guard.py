"""Commune visée par une promotion ouverte : ni supprimable ni déplaçable, refus journalisé (ECA-08-C, règle 12)."""
from datetime import timedelta
from unittest import mock

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.catalog.guards import ACTION_DELETE_REFUSED, ACTION_MOVE_REFUSED, CommuneInUse
from apps.catalog.models import City, Commune
from apps.identity.models import User
from apps.moderation.models import AuditLog

from . import promotions_services as ps
from .models import Payment, Promotion
from .tests_promotion_commune import CommuneFixtures
from .tests_promotions import PromotionBase


class CommuneGuardBase(CommuneFixtures, PromotionBase):
    def setUp(self):
        super().setUp()
        self.make_places()
        response = self.buy(commune_id=str(self.gombe.pk))
        self.assertEqual(response.status_code, 201, response.content)
        self.promotion = Promotion.objects.get()

    def refusals(self, action):
        return AuditLog.objects.filter(action=action, target_type='commune', target_id=self.gombe.pk)

    def still_in_place(self):
        self.assertEqual(Commune.objects.get(pk=self.gombe.pk).city_id, self.city.pk)


class CommuneRecheckUnderLockTests(CommuneFixtures, PromotionBase):
    def setUp(self):
        super().setUp()
        self.make_places()

    def test_a_commune_removed_while_the_buyer_waits_for_the_lock_is_refused(self):
        """Une seule connexion : la suppression concurrente est simulée à la prise du verrou."""
        real_lock = ps.lock_row

        def lock_row(model, pk, **kwargs):
            Commune.objects.filter(pk=self.limete.pk).delete()
            real_lock(model, pk, **kwargs)

        with mock.patch.object(ps, 'lock_row', lock_row):
            response = self.buy(commune_id=str(self.limete.pk))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('commune_id', response.json())
        self.assertEqual((Promotion.objects.count(), Payment.objects.count()), (0, 0))


class CommuneOrmGuardTests(CommuneGuardBase):
    def test_the_managers_expose_no_delete(self):
        self.assertFalse(hasattr(Commune.objects, 'delete'))
        self.assertFalse(hasattr(City.objects, 'delete'))

    def assert_refused(self, action, operation):
        before = self.refusals(action).count()
        with self.assertRaises(CommuneInUse):
            operation()
        self.still_in_place()
        self.assertEqual(self.refusals(action).count(), before + 1)

    def test_every_deletion_path_is_refused_and_journaled(self):
        for operation in (
            lambda: Commune.objects.get(pk=self.gombe.pk).delete(),
            lambda: Commune.objects.filter(pk=self.gombe.pk).delete(),
            lambda: self.city.communes.all().delete(),
            lambda: City.objects.get(pk=self.city.pk).delete(),
            lambda: City.objects.filter(pk=self.city.pk).delete(),
        ):
            self.assert_refused(ACTION_DELETE_REFUSED, operation)
        self.assertTrue(City.objects.filter(pk=self.city.pk).exists())

    def test_every_city_change_is_refused_and_journaled(self):
        def save():
            commune = Commune.objects.get(pk=self.gombe.pk)
            commune.city = self.other_city
            commune.save()

        for operation in (save, lambda: Commune.objects.filter(pk=self.gombe.pk).update(city=self.other_city)):
            self.assert_refused(ACTION_MOVE_REFUSED, operation)

    def test_renaming_and_untargeted_communes_stay_free(self):
        commune = Commune.objects.get(pk=self.gombe.pk)
        commune.name = 'La Gombe'
        commune.save()
        self.limete.city = self.other_city
        self.limete.save()
        self.limete.delete()
        self.other_city.delete()
        self.assertFalse(AuditLog.objects.filter(action__in=(ACTION_DELETE_REFUSED, ACTION_MOVE_REFUSED)).exists())

    def test_suspended_and_active_promotions_protect_the_commune(self):
        for status in (Promotion.ACTIVE, Promotion.SUSPENDED):
            Promotion.objects.filter(pk=self.promotion.pk).update(
                status=status, ends_at=timezone.now() + timedelta(days=1))
            self.assert_refused(ACTION_DELETE_REFUSED, self.gombe.delete)

    def test_a_closed_or_elapsed_promotion_no_longer_protects_the_commune(self):
        now = timezone.now()
        cases = (
            {'status': Promotion.CANCELLED, 'ends_at': None},
            {'status': Promotion.EXPIRED, 'ends_at': now - timedelta(days=1)},
            {'status': Promotion.ACTIVE, 'ends_at': now - timedelta(seconds=1)},
            {'status': Promotion.SUSPENDED, 'ends_at': None},  # jamais diffusée
        )
        for values in cases:
            Promotion.objects.filter(pk=self.promotion.pk).update(**values)
            commune = Commune.objects.create(city=self.city, name=f"Essai {values['status']} {values['ends_at']}")
            Promotion.objects.filter(pk=self.promotion.pk).update(commune_id=commune.pk)
            commune.delete()
        self.assertFalse(AuditLog.objects.filter(action=ACTION_DELETE_REFUSED).exists())


@override_settings(ADMIN_ENABLED=True, ADMIN_ALLOWED_IPS=[])
class CommuneAdminGuardTests(CommuneGuardBase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser(
            email='root@example.com', password='x', full_name='Personnel')
        self.client.force_login(self.admin)

    def assert_journaled_by_admin(self, action):
        self.assertTrue(self.refusals(action).exists())
        self.assertEqual({entry.actor_id for entry in self.refusals(action)}, {self.admin.pk})

    def test_deleting_the_commune_or_its_city_is_refused(self):
        for url in (reverse('admin:catalog_commune_delete', args=[self.gombe.pk]),
                    reverse('admin:catalog_city_delete', args=[self.city.pk])):
            page = self.client.get(url)
            self.assertContains(page, 'visée par une promotion en cours')
            self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code, 200)
            self.still_in_place()
        self.assert_journaled_by_admin(ACTION_DELETE_REFUSED)

    def test_the_bulk_deletion_is_refused(self):
        for model, pk in (('commune', self.gombe.pk), ('city', self.city.pk)):
            response = self.client.post(reverse(f'admin:catalog_{model}_changelist'), {
                'action': 'delete_selected', '_selected_action': [str(pk)], 'post': 'yes'})
            self.assertEqual(response.status_code, 200)
            self.still_in_place()
        self.assert_journaled_by_admin(ACTION_DELETE_REFUSED)

    def test_the_city_cannot_be_changed_in_the_form(self):
        url = reverse('admin:catalog_commune_change', args=[self.gombe.pk])
        response = self.client.post(url, {'city': str(self.other_city.pk), 'name': 'Gombe'})
        self.assertContains(response, 'sa ville ne peut pas changer')
        self.still_in_place()
        self.assert_journaled_by_admin(ACTION_MOVE_REFUSED)
        # Le reste de la fiche reste modifiable.
        renamed = self.client.post(url, {'city': str(self.city.pk), 'name': 'La Gombe'})
        self.assertEqual(renamed.status_code, 302)
