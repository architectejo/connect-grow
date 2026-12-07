"""L1-19-B2 : effets des restrictions ciblées d'organisation sur les routes de `marketplace` et de messagerie (ADR 0011
§4.2, §6.1 ; contrat L1-17 §2.2 et §5).

- `PUBLICATION_BLOCK` : création, modification, renouvellement, reprise, ajout de photo refusés aux membres
  (`403 DENY_RESTRICTION` + `measure`) ; la mise en pause et la suppression restent permises ;
- `CONTACT_BLOCK` : contact, révélation et échange refusés à l'acheteur par le refus NEUTRE `seller_contact_unavailable`
  (corps identique à celui d'une organisation sans canal) ; canaux vides ;
- `MESSAGING_BLOCK` : nouvelle conversation et nouveau message de l'acheteur refusés (neutre) ; l'équipe ne répond plus
  (`DENY_RESTRICTION`) mais lit toujours l'historique ;
- un acheteur ou un tiers ne reçoit jamais `DENY_RESTRICTION` ni `measure`.
"""
import json

from django.urls import reverse

from apps.common.factories import make_test_image
from apps.identity.models import Membership
from apps.identity.testing import lift_all, make_suspended
from apps.messaging.models import Conversation, Message
from apps.platform_core.testing import dispatch_outbox_now

from .models import ContactEvent, Offer
from .tests_contexts import ctx_header
from .tests_org_contact import OrgContactBase

DENIAL_DETAIL = "Cette action est actuellement restreinte pour cette organisation."
MESSAGES = '/api/v1/interactions/messages/'


def denial(measure):
    return {'detail': DENIAL_DETAIL, 'code': 'DENY_RESTRICTION', 'measure': measure}


class PublicationBlockTests(OrgContactBase):
    def setUp(self):
        super().setUp()
        make_suspended(self.org, measure='PUBLICATION_BLOCK')

    def act(self, user, name, **kwargs):
        self.client.force_authenticate(user)
        return self.client.post(reverse(name, args=[self.offer.id]), **kwargs)

    def test_creation_is_refused_to_the_members_who_hold_the_capability(self):
        for role in ('OWNER', 'ADMIN', 'EDITOR'):
            response = self.create(self.team[role], ctx_header('ORGANIZATION', self.org.pk))
            with self.subTest(role=role):
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), denial('PUBLICATION_BLOCK'))
        self.assertEqual(Offer.objects.filter(seller_context_id=self.org.pk).count(), 1)  # l'offre de départ seule

    def test_the_role_refusal_comes_first_and_carries_no_measure(self):
        response = self.create(self.team['ANALYST'], ctx_header('ORGANIZATION', self.org.pk))
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'))
        self.assertNotIn('measure', response.json())

    def test_the_personal_context_of_a_member_is_not_restricted(self):
        response = self.create(self.team['EDITOR'])
        self.assertEqual(response.status_code, 201, response.content)

    def test_edit_renew_sold_unpause_and_photos_are_refused(self):
        self.client.force_authenticate(self.team['EDITOR'])
        edit = self.client.patch(reverse('offer-detail', args=[self.offer.id]), {'price': 250})
        self.assertEqual((edit.status_code, edit.json()), (403, denial('PUBLICATION_BLOCK')))
        for name in ('offer-renew', 'offer-mark-sold', 'offer-unpause'):
            with self.subTest(action=name):
                response = self.act(self.team['EDITOR'], name)
                self.assertEqual((response.status_code, response.json()), (403, denial('PUBLICATION_BLOCK')))
        photo = self.act(self.team['EDITOR'], 'offer-images', data={'image': make_test_image()}, format='multipart')
        self.assertEqual((photo.status_code, photo.json()['code']), (403, 'DENY_RESTRICTION'))
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, Offer.STATUS_ACTIVE)

    def test_pausing_and_deleting_stay_permitted(self):
        """Réduire l'exposition est toujours permis (ADR 0011 §4.2)."""
        self.assertEqual(self.act(self.team['EDITOR'], 'offer-pause').status_code, 200)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, Offer.STATUS_PAUSED)
        self.assertEqual(self.act(self.team['OWNER'], 'offer-soft-delete').status_code, 200)
        self.assertEqual(self.act(self.team['OWNER'], 'offer-restore').status_code, 200)
        self.client.force_authenticate(self.team['OWNER'])
        self.assertEqual(self.client.delete(reverse('offer-hard-delete', args=[self.offer.id])).status_code, 200)

    def test_an_analyst_still_cannot_pause_and_a_stranger_gets_the_uniform_answer(self):
        response = self.act(self.team['ANALYST'], 'offer-pause')
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'))
        self.client.force_authenticate(self.buyer)
        response = self.client.post(reverse('offer-pause', args=[self.offer.id]))
        self.assertNotEqual(response.status_code, 200)
        self.assertNotIn('DENY_RESTRICTION', response.content.decode())

    def test_lifting_the_restriction_reopens_publication(self):
        lift_all(self.org)
        self.assertEqual(self.create(self.team['EDITOR'], ctx_header('ORGANIZATION', self.org.pk)).status_code, 201)

    def test_the_offer_stays_public_and_the_other_organizations_are_unaffected(self):
        self.offer.refresh_from_db()
        self.assertTrue(self.offer.seller_is_public)
        other = self.org_offer(org=self.other_org)
        self.join(self.team['EDITOR'], org=self.other_org, role='EDITOR')
        response = self.create(self.team['EDITOR'], ctx_header('ORGANIZATION', self.other_org.pk))
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(other.pk)


class ContactBlockTests(OrgContactBase):
    def sans_canal_body(self):
        """Corps du refus d'une organisation sans destinataire (cas de référence du contrat)."""
        Membership.objects.filter(organization=self.org, role__in=('OWNER', 'ADMIN')).update(
            status=Membership.STATUS_REVOKED,
        )
        body = self.contact().json()
        Membership.objects.filter(organization=self.org, role__in=('OWNER', 'ADMIN')).update(
            status=Membership.STATUS_ACTIVE,
        )
        return body

    def test_contact_reveal_and_exchange_get_the_neutral_refusal_with_the_reference_body(self):
        self.enable_exchange()
        self.open_phone_channels()
        reference = self.sans_canal_body()
        self.assertEqual(reference['code'], 'seller_contact_unavailable')
        make_suspended(self.org, measure='CONTACT_BLOCK')
        responses = {
            'contact': self.contact(),
            'reveal': self.reveal('CALL'),
            'exchange': self.client.post(reverse('exchange-list'), {'post': str(self.offer.id), 'message': 'Troc ?'}),
        }
        for name, response in responses.items():
            with self.subTest(route=name):
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), reference)  # corps strictement égal : aucune mesure révélée
                self.assertNotIn('measure', response.json())
                self.assertNotIn('DENY_RESTRICTION', response.content.decode())
        self.assertEqual(ContactEvent.objects.count(), 0)

    def test_the_channels_of_the_offer_are_empty_and_nothing_else_leaks(self):
        make_suspended(self.org, measure='CONTACT_BLOCK')
        self.client.force_authenticate(None)
        shown = self.get_offer(self.offer)
        self.assertEqual(shown['allowed_channels'], [])
        blob = json.dumps(shown)
        for secret in ('CONTACT_BLOCK', 'restriction', 'FULL_SUSPENSION'):
            self.assertNotIn(secret, blob)

    def test_the_team_is_not_blocked_and_lifting_restores_the_contact(self):
        make_suspended(self.org, measure='CONTACT_BLOCK')
        self.client.force_authenticate(self.team['OWNER'])
        self.assertEqual(self.client.get(reverse('offer-detail', args=[self.offer.id])).status_code, 200)
        lift_all(self.org)
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.contact().status_code, 201)

    def test_a_third_party_never_receives_a_member_refusal(self):
        make_suspended(self.org, measure='CONTACT_BLOCK')
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        for user in (self.buyer, self.seller):
            self.client.force_authenticate(user)
            for response in (self.contact(), self.reveal('CALL')):
                with self.subTest(user=user.email):
                    self.assertEqual(response.json()['code'], 'seller_contact_unavailable')


class MessagingBlockTests(OrgContactBase):
    def open_conversation(self):
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.contact().status_code, 201)
        dispatch_outbox_now()
        return Conversation.objects.get()

    def post_message(self, user, conversation, content='Bonjour la suite'):
        self.client.force_authenticate(user)
        return self.client.post(MESSAGES, {'conversation': str(conversation.pk), 'content': content}, format='json')

    def test_a_new_conversation_is_refused_to_the_buyer(self):
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        self.enable_exchange()
        for response in (
            self.contact(),
            self.client.post(reverse('exchange-list'), {'post': str(self.offer.id), 'message': 'Troc ?'}),
        ):
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()['code'], 'seller_contact_unavailable')
            self.assertNotIn('measure', response.json())
        self.assertEqual(Conversation.objects.count(), 0)

    def test_the_buyer_cannot_write_in_an_open_conversation_but_still_reads_it(self):
        conversation = self.open_conversation()
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        refused = self.post_message(self.buyer, conversation)
        self.assertEqual((refused.status_code, refused.json()['code']), (403, 'seller_contact_unavailable'))
        self.assertNotIn('measure', refused.json())
        self.assertEqual(Message.objects.filter(conversation=conversation).count(), 1)
        self.client.force_authenticate(self.buyer)
        history = self.client.get(MESSAGES, {'conversation': str(conversation.pk)})
        self.assertEqual(history.status_code, 200)
        data = history.json()
        self.assertGreaterEqual(len(data['results'] if isinstance(data, dict) else data), 1)

    def test_the_team_cannot_reply_but_reads_and_marks_read(self):
        conversation = self.open_conversation()
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        for role in ('OWNER', 'ADMIN'):
            response = self.post_message(self.team[role], conversation)
            with self.subTest(role=role):
                self.assertEqual((response.status_code, response.json()), (403, denial('MESSAGING_BLOCK')))
        self.assertEqual(Message.objects.filter(conversation=conversation).count(), 1)
        self.client.force_authenticate(self.team['OWNER'])
        self.assertEqual(self.client.get(MESSAGES, {'conversation': str(conversation.pk)}).status_code, 200)
        read = self.client.post(f'/api/v1/interactions/conversations/{conversation.pk}/read/')
        self.assertEqual(read.status_code, 200)

    def test_contact_block_alone_leaves_the_open_conversation_untouched(self):
        conversation = self.open_conversation()
        make_suspended(self.org, measure='CONTACT_BLOCK')
        self.assertEqual(self.post_message(self.buyer, conversation).status_code, 201)
        self.assertEqual(self.post_message(self.team['OWNER'], conversation, 'Réponse').status_code, 201)

    def test_lifting_restores_both_sides(self):
        conversation = self.open_conversation()
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        lift_all(self.org)
        self.assertEqual(self.post_message(self.buyer, conversation).status_code, 201)
        self.assertEqual(self.post_message(self.team['ADMIN'], conversation, 'Réponse').status_code, 201)

    def test_reveal_is_not_a_messaging_entry(self):
        self.open_phone_channels()
        make_suspended(self.org, measure='MESSAGING_BLOCK')
        self.client.force_authenticate(self.buyer)
        self.assertEqual(self.reveal('CALL').status_code, 201)
