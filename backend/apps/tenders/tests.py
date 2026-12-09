"""DEMO-E : appels d'offres et soumissions scellées."""
from datetime import timedelta

from django.contrib import admin
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.identity.models import Membership, Organization, ProviderProfile, User
from apps.moderation.models import AuditLog

from .models import Tender, TenderSubmission

PDF = b'%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n'
AMOUNT = '98765.43'
NOTE = 'Note confidentielle SENTINELLE'
BIDDER_NAME = 'Fournisseur Zorglub'


def pdf(content=PDF):
    return SimpleUploadedFile('offre.pdf', content, content_type='application/pdf')


class Base(APITestCase):
    def setUp(self):
        cache.clear()
        self.org, self.owner = self.organization('ONG Acheteuse', 'owner@example.com')
        self.editor = self.member(self.org, 'editor@example.com', 'EDITOR')
        self.analyst = self.member(self.org, 'analyst@example.com', 'ANALYST')
        self.bidder_org, self.bidder = self.organization(BIDDER_NAME, 'bidder@example.com')
        self.bidder_editor = self.member(self.bidder_org, 'be@example.com', 'EDITOR')
        self.provider_user = User.objects.create_user(email='p@example.com', password='x', full_name='Presta')
        self.provider = ProviderProfile.objects.create(user=self.provider_user, display_name='Presta Services')
        self.stranger = User.objects.create_user(email='s@example.com', password='x', full_name='Inconnu')
        self.staff = User.objects.create_superuser(email='root@example.com', password='x', full_name='Root')
        self.anon = APIClient()
        self.tender = Tender.objects.create(
            organization_id=self.org.pk, reference='AO-1', title='Achat de portables',
            description='Dix portables.', closes_at=timezone.now() + timedelta(days=3),
        )

    def organization(self, name, email):
        organization = Organization.objects.create(name=name, org_type='ENTREPRISE')
        return organization, self.member(organization, email, 'OWNER')

    def member(self, organization, email, role):
        user = User.objects.create_user(email=email, password='x', full_name=role.title())
        Membership.objects.create(organization=organization, user=user, role=role)
        return user

    def as_user(self, user, context=None):
        client = APIClient()
        client.force_authenticate(user)
        if context is not None:
            kind = 'PROVIDER' if isinstance(context, ProviderProfile) else 'ORGANIZATION'
            client.credentials(HTTP_X_CONTEXT=f'{kind}:{context.pk}')
        return client

    def submit(self, user=None, context=None, **data):
        payload = {'amount': AMOUNT, 'currency': 'USD', 'document': pdf(), 'note': NOTE, **data}
        return self.as_user(user or self.bidder, context or self.bidder_org).post(
            reverse('tender_submit', args=[self.tender.pk]), payload, format='multipart',
        )

    def org_url(self, name, *args):
        return reverse(name, args=[self.org.pk, self.tender.pk, *args])

    def close(self):
        Tender.objects.filter(pk=self.tender.pk).update(closes_at=timezone.now() - timedelta(seconds=1))


class SealingTests(Base):
    def test_before_closing_only_the_count_is_visible(self):
        submission_id = self.submit().json()['id']
        self.assertEqual(self.submit(self.provider_user, self.provider).status_code, 201)
        document_url = reverse('tender_document', args=[submission_id])
        owner = self.as_user(self.owner)

        sealed = owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual((sealed.status_code, sealed.json()['code']), (403, 'submissions_sealed'))
        self.assertEqual(sealed.json()['submissions_count'], 2)
        self.assertEqual(owner.get(document_url).json()['code'], 'submissions_sealed')
        listing = owner.get(reverse('tender_org_list', args=[self.org.pk]))
        self.assertEqual(listing.json()['results'][0]['submissions_count'], 2)
        self.assertTrue(listing.json()['results'][0]['sealed'])
        detail = owner.get(self.org_url('tender_org_detail'))
        public = self.anon.get(reverse('tender_detail', args=[self.tender.pk]))
        self.assertNotIn('submissions_count', public.json())
        award = owner.post(self.org_url('tender_org_award'), {'submission_id': submission_id})
        self.assertEqual(award.json()['code'], 'tender_not_closed')
        for response in (sealed, listing, detail, public, award):
            for secret in (AMOUNT, NOTE, BIDDER_NAME, 'Presta'):
                self.assertNotIn(secret, response.content.decode())
        self.assertFalse(AuditLog.objects.filter(action='TENDER_SUBMISSIONS_OPENED').exists())

    def test_admin_and_audit_log_do_not_reveal_a_sealed_bid(self):
        self.submit()
        self.assertNotIn(TenderSubmission, admin.site._registry)
        self.client.force_login(self.staff)
        for url in (
            reverse('admin:tenders_tender_changelist'),
            reverse('admin:tenders_tender_change', args=[self.tender.pk]),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            for secret in (AMOUNT, NOTE, BIDDER_NAME):
                self.assertNotIn(secret, response.content.decode())
        entry = AuditLog.objects.get(action='TENDER_SUBMISSION_RECEIVED')
        self.assertEqual((entry.actor, entry.details, entry.target_id), (None, '', self.tender.pk))
        # Le superutilisateur n'a aucun passe-droit sur l'API.
        staff = self.as_user(self.staff)
        self.assertEqual(staff.get(self.org_url('tender_org_submissions')).status_code, 403)
        document = reverse('tender_document', args=[TenderSubmission.objects.get().pk])
        self.assertEqual(staff.get(document).status_code, 404)

    def test_deadline_can_never_be_brought_forward(self):
        url = self.org_url('tender_org_detail')
        owner = self.as_user(self.owner)
        earlier = (timezone.now() + timedelta(hours=5)).isoformat()
        self.assertIn('closes_at', owner.patch(url, {'closes_at': earlier}, format='json').json())
        later = (timezone.now() + timedelta(days=9)).isoformat()
        self.assertEqual(owner.patch(url, {'closes_at': later}, format='json').status_code, 200)
        self.submit()
        response = owner.patch(url, {'description': 'Autre besoin'}, format='json')
        self.assertEqual(response.json()['code'], 'tender_has_submissions')
        self.close()
        self.assertEqual(owner.patch(url, {'closes_at': later}, format='json').json()['code'], 'tender_closed')

    def test_after_closing_opening_is_logged_once_and_award_is_possible(self):
        submission_id = self.submit().json()['id']
        self.close()
        owner = self.as_user(self.owner)
        response = owner.get(self.org_url('tender_org_submissions'))
        self.assertEqual(response.status_code, 200, response.content)
        row = response.json()['results'][0]
        self.assertEqual((row['amount'], row['bidder']['name'], row['note']), (AMOUNT, BIDDER_NAME, NOTE))
        owner.get(self.org_url('tender_org_submissions'))
        opening = AuditLog.objects.get(action='TENDER_SUBMISSIONS_OPENED')
        self.assertEqual(opening.actor, self.owner)

        document = owner.get(reverse('tender_document', args=[submission_id]))
        self.assertEqual(b''.join(document.streaming_content), PDF)
        self.assertTrue(AuditLog.objects.filter(action='TENDER_SUBMISSION_DOWNLOADED').exists())
        for user in (self.editor, self.analyst):
            self.assertEqual(self.as_user(user).get(self.org_url('tender_org_submissions')).status_code, 403)
        self.assertEqual(
            self.as_user(self.stranger).get(reverse('tender_document', args=[submission_id])).status_code, 404,
        )

        award = owner.post(
            self.org_url('tender_org_award'), {'submission_id': submission_id, 'publish_winner': True}, format='json',
        )
        self.assertEqual((award.json()['status'], award.json()['awarded_to']), ('AWARDED', BIDDER_NAME))
        self.assertEqual(
            self.anon.get(reverse('tender_detail', args=[self.tender.pk])).json()['awarded_to'], BIDDER_NAME,
        )
        self.assertTrue(AuditLog.objects.filter(action='TENDER_AWARDED').exists())

    def test_scheduled_command_opens_due_tenders_only(self):
        self.submit()
        call_command('open_tender_submissions', stdout=__import__('io').StringIO())
        self.assertIsNone(Tender.objects.get().opened_at)
        self.close()
        for _ in range(2):
            call_command('open_tender_submissions', stdout=__import__('io').StringIO())
        self.assertIsNotNone(Tender.objects.get().opened_at)
        self.assertIsNone(AuditLog.objects.get(action='TENDER_SUBMISSIONS_OPENED').actor)

    def test_cancelled_tender_stays_sealed_for_ever(self):
        submission_id = self.submit().json()['id']
        owner = self.as_user(self.owner)
        self.assertEqual(owner.post(self.org_url('tender_org_cancel')).json()['status'], 'CANCELLED')
        self.close()
        self.assertEqual(owner.get(self.org_url('tender_org_submissions')).json()['code'], 'tender_cancelled')
        self.assertEqual(
            owner.get(reverse('tender_document', args=[submission_id])).json()['code'], 'tender_cancelled',
        )
        self.assertIsNone(Tender.objects.get().opened_at)


class BidderTests(Base):
    def test_receipt_replacement_and_own_access(self):
        first = self.submit()
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(len(first.json()['document_sha256']), 64)
        second = self.submit(amount='100.00')
        self.assertEqual((second.status_code, second.json()['amount']), (200, '100.00'))
        self.assertEqual(second.json()['receipt_reference'], first.json()['receipt_reference'])
        client = self.as_user(self.bidder, self.bidder_org)
        self.assertEqual(client.get(reverse('tender_my_submissions')).json()['count'], 1)
        response = client.get(reverse('tender_document', args=[first.json()['id']]))
        self.assertEqual(response.status_code, 200)
        response.close()
        other = self.as_user(self.provider_user, self.provider)
        self.assertEqual(other.get(reverse('tender_my_submissions')).json()['count'], 0)
        self.assertEqual(other.get(reverse('tender_document', args=[first.json()['id']])).status_code, 404)
        url = reverse('tender_my_submission', args=[self.tender.pk])
        self.assertEqual(client.delete(url).status_code, 204)
        self.assertFalse(TenderSubmission.objects.exists())

    def test_refusals(self):
        self.assertEqual(
            self.anon.post(reverse('tender_submit', args=[self.tender.pk]), {}, format='multipart').status_code, 401,
        )
        personal = self.as_user(self.stranger).post(
            reverse('tender_submit', args=[self.tender.pk]), {}, format='multipart',
        )
        self.assertEqual(personal.json()['code'], 'bidder_context_required')
        self.assertEqual(self.submit(self.bidder_editor).status_code, 403)
        self.assertEqual(self.submit(self.stranger).status_code, 403)
        self.assertEqual(self.submit(self.owner, self.org).json()['code'], 'own_tender')
        self.assertIn('document', self.submit(document=pdf(b'pas un pdf')).json())
        self.assertIn('amount', self.submit(amount='-5').json())
        self.close()
        self.assertEqual(self.submit().json()['code'], 'tender_closed')
        self.assertFalse(TenderSubmission.objects.exists())

    def test_publisher_member_cannot_read_a_sealed_bid_through_another_context(self):
        submission_id = self.submit().json()['id']
        # La même personne rejoint ensuite l'émetteur : elle ne lit plus l'offre avant la clôture.
        Membership.objects.create(organization=self.org, user=self.bidder, role='ADMIN')
        client = self.as_user(self.bidder, self.bidder_org)
        self.assertEqual(client.get(reverse('tender_my_submissions')).json()['count'], 0)
        self.assertEqual(client.get(reverse('tender_my_submission', args=[self.tender.pk])).status_code, 404)
        self.assertEqual(client.get(reverse('tender_document', args=[submission_id])).status_code, 403)
        self.close()
        self.assertEqual(client.get(reverse('tender_my_submissions')).json()['count'], 1)


class PublicationTests(Base):
    def create(self, user, **extra):
        data = {
            'reference': 'ao-2', 'title': 'Fourniture de chaises', 'description': 'Cent chaises.',
            'closes_at': (timezone.now() + timedelta(days=2)).isoformat(), **extra,
        }
        return self.as_user(user).post(reverse('tender_org_list', args=[self.org.pk]), data, format='json')

    def test_publication_rights_and_validation(self):
        response = self.create(self.owner)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['reference'], 'AO-2')
        self.assertEqual(self.create(self.owner).json()['code'], 'reference_taken')
        for user in (self.editor, self.analyst, self.stranger, self.bidder):
            self.assertEqual(self.create(user, reference='x-9').status_code, 403)
        soon = (timezone.now() + timedelta(minutes=5)).isoformat()
        self.assertIn('closes_at', self.create(self.owner, reference='x', closes_at=soon).json())
        self.assertIn('offline_instructions', self.create(self.owner, reference='y', submission_mode='OFFLINE').json())
        self.assertEqual(self.anon.get(reverse('tender_list')).json()['count'], 2)
        self.close()
        self.assertEqual(self.anon.get(reverse('tender_list')).json()['count'], 1)
        self.assertEqual(self.anon.get(reverse('tender_list'), {'include_closed': 'true'}).json()['count'], 2)


class DemoSeedTests(APITestCase):
    def test_seed_demo_creates_recruitment_data_once_and_keeps_bids_sealed(self):
        import io

        from django.test import override_settings

        from apps.jobs.models import JobApplication, JobOffer

        def run():
            with override_settings(DEBUG=True, PAYMENTS_PROVIDER='', PAYMENTS_ALLOW_FAKE_PROVIDER=False):
                out = io.StringIO()
                call_command('seed_demo', stdout=out, days=2, password='Mot-de-passe-demo-42')
                return out.getvalue()

        output = run()
        self.assertNotIn("Offre d'emploi", output)
        self.assertNotIn("Appel d'offres AO", output)
        counts = (JobOffer.objects.count(), JobApplication.objects.count(), Tender.objects.count(),
                  TenderSubmission.objects.count())
        self.assertEqual(counts, (6, 6, 3, 4))
        self.assertEqual(Tender.objects.filter(opened_at__isnull=False).count(), 1)
        run()
        self.assertEqual(counts, (JobOffer.objects.count(), JobApplication.objects.count(), Tender.objects.count(),
                                  TenderSubmission.objects.count()))


class OrganizationFilterTests(Base):
    def test_organization_filter_scopes_and_validates(self):
        draft_like = Tender.objects.create(
            organization_id=self.org.pk, reference='AO-ANN', title='Annulé', description='x',
            closes_at=timezone.now() + timedelta(days=3), status=Tender.STATUS_CANCELLED,
        )
        other = Tender.objects.create(
            organization_id=self.bidder_org.pk, reference='AO-2', title='Autre', description='x',
            closes_at=timezone.now() + timedelta(days=3),
        )
        url = reverse('tender_list')
        ids = [r['id'] for r in self.anon.get(url, {'organization': str(self.org.pk)}).json()['results']]
        self.assertEqual(ids, [str(self.tender.pk)])
        self.assertNotIn(str(draft_like.pk), ids)
        ids = [r['id'] for r in self.anon.get(url, {'organization': str(self.bidder_org.pk)}).json()['results']]
        self.assertEqual(ids, [str(other.pk)])
        self.assertEqual(self.anon.get(url, {'organization': 'oups'}).status_code, 400)
