"""L1-19-B2 : notifications de restriction d'organisation (ADR 0011 §7, contrat L1-17 §2.4).

Pose, modification (QU-2), levée et expiration préviennent les administrateurs (`org.view_restrictions`) ; textes neutres,
lien vers `/organizations/<id>/restrictions` ; jamais le motif communiqué, la catégorie, la mesure, l'auteur ni la note
interne ; la suspension totale qui change la visibilité reste annoncée à toute l'équipe sans doublon."""
from datetime import timedelta

from django.utils import timezone

from apps.identity import services as identity_services
from apps.identity.models import OrganizationRestriction
from apps.platform_core.registry import get_subscriber

from .models import Notification
from .tests_contexts import NotificationContextBase

SENTINELS = ('NOTE-INTERNE-SENTINELLE', 'MOTIF-COMMUNIQUE-SENTINELLE')


class RestrictionNotificationTests(NotificationContextBase):
    def setUp(self):
        super().setUp()
        self.settle()
        self.staff = self.staff_user()
        self.administrators = {self.owner.pk, self.admin.pk}

    def impose(self, measure='PUBLICATION_BLOCK', **kwargs):
        return identity_services.impose_restriction(self.staff, self.org.pk, measure, 'other', **kwargs)

    def recipients(self):
        return {n.user_id for n in Notification.objects.all()}

    def test_the_subscriber_is_registered(self):
        self.assertIsNotNone(get_subscriber('notifications.notify_organization_restriction'))

    def test_a_targeted_pose_notifies_only_the_administrators(self):
        self.impose(communicated_reason=SENTINELS[1], internal_note=SENTINELS[0])
        self.deliver()
        self.assertEqual(self.recipients(), self.administrators)
        for notification in Notification.objects.all():
            self.assertEqual((notification.context_type, notification.context_id), ('ORGANIZATION', self.org.pk))
            self.assertEqual(notification.link, f'/organizations/{self.org.pk}/restrictions')
            self.assertEqual(
                notification.content,
                f"Une restriction s'applique à « {self.org.name} ». Consultez le détail et l'action requise.",
            )

    def test_texts_never_carry_the_reason_the_category_the_measure_the_author_or_the_note(self):
        self.impose(communicated_reason=SENTINELS[1], internal_note=SENTINELS[0], ends_at=timezone.now() + timedelta(days=3))
        restriction = OrganizationRestriction.objects.get()
        identity_services.update_restriction_disclosure(self.staff, restriction.pk, communicated_reason=SENTINELS[1])
        identity_services.lift_restriction(self.staff, restriction.pk, 'resolved')
        self.deliver()
        self.assertEqual(Notification.objects.count(), 6)  # pose, mise à jour, levée x deux administrateurs
        for notification in Notification.objects.all():
            blob = f'{notification.title} {notification.content} {notification.link}'
            for secret in (*SENTINELS, 'PUBLICATION_BLOCK', 'Publication', self.staff.full_name, self.staff.email,
                           str(self.staff.pk), 'Autre motif', str(restriction.pk)):
                self.assertNotIn(secret, blob)

    def test_update_and_lift_texts_follow_the_contract(self):
        restriction = self.impose()
        self.deliver()
        Notification.objects.all().delete()
        identity_services.update_restriction_disclosure(self.staff, restriction.pk, disclosure='LIMITED')
        self.deliver()
        self.assertEqual(
            {n.content for n in Notification.objects.all()},
            {f"La restriction appliquée à « {self.org.name} » a été mise à jour. Consultez le détail."},
        )
        self.assertEqual(self.recipients(), self.administrators)
        Notification.objects.all().delete()
        identity_services.lift_restriction(self.staff, restriction.pk, 'resolved')
        self.deliver()
        self.assertEqual(
            {n.content for n in Notification.objects.all()},
            {f"La restriction appliquée à « {self.org.name} » a été levée."},
        )
        self.assertEqual(self.recipients(), self.administrators)

    def test_expiry_notifies_the_administrators(self):
        restriction = self.impose(ends_at=timezone.now() + timedelta(days=1))
        self.deliver()
        Notification.objects.all().delete()
        OrganizationRestriction.objects.filter(pk=restriction.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        identity_services.expire_organization_restrictions()
        self.deliver()
        self.assertEqual(self.recipients(), self.administrators)
        self.assertEqual({n.title for n in Notification.objects.all()}, {'Restriction levée'})

    def test_the_first_total_suspension_is_not_announced_twice(self):
        self.impose('FULL_SUSPENSION')
        self.deliver()
        per_user = {}
        for notification in Notification.objects.all():
            per_user[notification.user_id] = per_user.get(notification.user_id, 0) + 1
        self.assertEqual(set(per_user.values()), {1})
        self.assertEqual(set(per_user), {self.owner.pk, self.admin.pk, self.editor.pk, self.analyst.pk})

    def test_a_second_suspension_and_the_lifting_of_a_non_final_one_reach_the_administrators(self):
        first = self.impose('FULL_SUSPENSION')
        self.deliver()
        Notification.objects.all().delete()
        self.impose('FULL_SUSPENSION')
        self.deliver()
        self.assertEqual(self.recipients(), self.administrators)
        Notification.objects.all().delete()
        identity_services.lift_restriction(self.staff, first.pk, 'resolved')
        self.deliver()
        self.assertEqual(self.recipients(), self.administrators)
        self.assertEqual({n.title for n in Notification.objects.all()}, {'Restriction levée'})

    def test_the_last_suspension_lifted_is_announced_to_everyone_once(self):
        restriction = self.impose('FULL_SUSPENSION')
        self.deliver()
        Notification.objects.all().delete()
        identity_services.lift_restriction(self.staff, restriction.pk, 'resolved')
        self.deliver()
        self.assertEqual({n.title for n in Notification.objects.all()}, {'Organisation réactivée'})
        self.assertEqual(Notification.objects.count(), 4)

    def test_delivery_is_exactly_once_and_recipients_are_resolved_at_delivery(self):
        self.impose()
        identity_services.revoke_member(self.owner, self.org.pk, self.admin.pk)  # retiré avant la livraison
        self.deliver()
        restricted = Notification.objects.filter(title='Restriction appliquée')
        self.assertEqual({n.user_id for n in restricted}, {self.owner.pk})  # l'administrateur retiré n'est plus prévenu
        count = Notification.objects.count()
        self.deliver()
        self.assertEqual(Notification.objects.count(), count)
