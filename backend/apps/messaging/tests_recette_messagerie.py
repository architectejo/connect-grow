"""Recette QA-L2 : contact depuis une offre d'organisation, réponse d'équipe, lecture, tiers refusé."""
from apps.platform_core.testing import dispatch_outbox_now

from . import tests_organization as base
from .models import Conversation, Message


class MessagingJourneyTests(base.OrgMessagingBase):
    def client_of(self, user):
        client = base.APIClient()
        client.force_authenticate(user)
        return client

    def test_QAL2_contact_reply_read(self):
        buyer = self.client_of(self.buyer)
        contact = buyer.post('/api/v1/interactions/contacts/', {'post': str(self.offer.pk), 'message': 'Disponible ?'},
                             format='json')
        self.assertEqual(contact.status_code, 201, contact.content)
        dispatch_outbox_now()
        conversation = Conversation.objects.get()
        owner = self.client_of(self.team['OWNER'])
        context = {'HTTP_X_CONTEXT': f'ORGANIZATION:{self.org.pk}'}
        inbox = owner.get(base.CONVERSATIONS, **context)
        self.assertEqual(inbox.status_code, 200, inbox.content)
        self.assertNotIn('buyer@example.com', inbox.content.decode())

        reply = owner.post(base.MESSAGES, {'conversation': str(conversation.pk), 'content': 'Oui.'}, format='json')
        self.assertEqual(reply.status_code, 201, reply.content)
        seen = buyer.get(base.MESSAGES, {'conversation': str(conversation.pk)})
        for secret in ('Membre Owner', 'owner-secret', '+24397000000', str(self.team['OWNER'].pk)):
            self.assertNotIn(secret, seen.content.decode())
        read = buyer.post(f'{base.CONVERSATIONS}{conversation.pk}/read/')
        self.assertEqual(read.json(), {'marked': 1})

        for user in (self.stranger, self.team['EDITOR'], self.team['ANALYST']):
            client = self.client_of(user)
            self.assertEqual(client.get(f'{base.CONVERSATIONS}{conversation.pk}/').status_code, 404)
            self.assertEqual(client.post(base.MESSAGES, {'conversation': str(conversation.pk), 'content': 'x'},
                                         format='json').status_code, 400)
        for content in ('', '   ', 'a' * 2001):
            response = buyer.post(base.MESSAGES, {'conversation': str(conversation.pk), 'content': content},
                                  format='json')
            self.assertEqual(response.status_code, 400, len(content))
        self.assertEqual(base.APIClient().get(base.CONVERSATIONS).status_code, 401)
        # Aucun message des refus (tiers, vides, trop longs) n'a été enregistré.
        self.assertEqual(set(Message.objects.values_list('content', flat=True)) - {'Bonjour'}, {'Disponible ?', 'Oui.'})
        self.assertEqual(Message.objects.count(), 3)
