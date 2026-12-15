"""Recette QA-L2 : appel d'offres scellé, du dépôt à l'attribution."""
from django.core.management import call_command
from django.urls import reverse

from apps.moderation.models import AuditLog
from apps.notifications.models import Notification
from apps.platform_core.testing import dispatch_outbox_now

from . import tests as base
from .models import TenderSubmission


class SealedJourneyTests(base.Base):
    def test_QAL2_sealed_until_closing_then_awarded(self):
        first = self.submit()
        self.assertEqual(first.status_code, 201, first.content)
        replaced = self.submit()  # double envoi : remplacement, pas de doublon
        self.assertEqual(replaced.status_code, 200, replaced.content)
        self.assertEqual(TenderSubmission.objects.count(), 1)
        document = reverse('tender_document', args=[first.json()['id']])

        public = [self.anon.get(reverse('tender_list')),
                  self.anon.get(reverse('tender_detail', args=[self.tender.pk]))]
        owner = self.as_user(self.owner)
        private = [owner.get(reverse('tender_org_list', args=[self.org.pk])), owner.get(self.org_url('tender_org_detail')),
                   owner.get(self.org_url('tender_org_submissions')), owner.get(document),
                   owner.get(reverse('tender_my_submissions'))]
        for response in public + private:
            content = b'' if getattr(response, 'streaming', False) else response.content
            for secret in (base.AMOUNT, base.NOTE, base.BIDDER_NAME):
                self.assertNotIn(secret.encode(), content)
        self.assertEqual(private[2].status_code, 403)
        self.assertEqual(private[3].status_code, 403)
        for log in AuditLog.objects.all():
            self.assertNotIn(base.AMOUNT, f'{log.details}')
        early = owner.post(self.org_url('tender_org_award'), {'submission_id': first.json()['id']}, format='json')
        self.assertEqual((early.status_code, early.json()['code']), (409, 'tender_not_closed'))
        dispatch_outbox_now()
        for notification in Notification.objects.all():
            self.assertNotIn(base.AMOUNT, f'{notification.title} {notification.content}')

        self.close()
        call_command('open_tender_submissions', verbosity=0)
        late = self.submit()
        self.assertEqual((late.status_code, late.json()['code']), (409, 'tender_closed'))
        opened = owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual(opened.json()['results'][0]['amount'], base.AMOUNT)
        self.assertEqual(owner.get(document).status_code, 200)
        for user in (self.stranger, self.editor, self.analyst, self.provider_user):
            self.assertIn(self.as_user(user).get(document).status_code, (403, 404))
        awarded = owner.post(self.org_url('tender_org_award'), {'submission_id': first.json()['id']}, format='json')
        self.assertEqual(awarded.status_code, 200, awarded.content)
        again = owner.post(self.org_url('tender_org_award'), {'submission_id': first.json()['id']}, format='json')
        self.assertEqual(again.json()['code'], 'tender_already_awarded')
        detail = self.anon.get(reverse('tender_detail', args=[self.tender.pk])).json()
        self.assertEqual(detail['status'], 'AWARDED')
        self.assertIsNone(detail['awarded_to'])
