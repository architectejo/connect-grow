"""DEMO-E : offres d'emploi et candidatures (droits, confidentialité des CV)."""
import os
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from apps.identity.models import Membership, Organization, User
from apps.identity.testing import make_suspended
from apps.moderation.models import AuditLog
from apps.platform_core.models import OutboxEvent

from . import services
from .models import JobApplication, JobOffer, JobSettings

PDF = b'%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n'
# En-tête `Accept` envoyé par le front (`frontend/src/lib/recruitment.ts`, `PDF_REQUEST_ACCEPT`).
FRONT_PDF_ACCEPT = 'application/pdf, application/json'


def pdf(content=PDF, name='Mon CV Prive.pdf'):
    return SimpleUploadedFile(name, content, content_type='application/pdf')


class Base(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Atelier X', org_type='ENTREPRISE')
        self.owner = self.member('owner@example.com', 'OWNER')
        self.admin = self.member('admin@example.com', 'ADMIN')
        self.editor = self.member('editor@example.com', 'EDITOR')
        self.analyst = self.member('analyst@example.com', 'ANALYST')
        self.candidate = User.objects.create_user(
            email='candidat@example.com', password='x', full_name='Candide Un', phone='+243000009901',
        )
        self.stranger = User.objects.create_user(email='autre@example.com', password='x', full_name='Autre Personne')
        self.other_org = Organization.objects.create(name='Boutique Y', org_type='BOUTIQUE')
        self.other_owner = User.objects.create_user(email='y@example.com', password='x', full_name='Gérant Y')
        Membership.objects.create(organization=self.other_org, user=self.other_owner, role='OWNER')
        self.anon = APIClient()

    def member(self, email, role):
        user = User.objects.create_user(email=email, password='x', full_name=role.title())
        Membership.objects.create(organization=self.org, user=user, role=role)
        return user

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def offer(self, **fields):
        values = {
            'organization_id': self.org.pk, 'title': 'Menuisier confirmé', 'contract_type': 'CDI',
            'description': 'Fabrication de meubles.', 'deadline': timezone.now() + timedelta(days=10),
            'published_at': timezone.now(),
        }
        values.update(fields)
        return JobOffer.objects.create(**values)

    def apply(self, offer, user=None, **data):
        payload = {'cv': pdf(), 'message': 'Bonjour', 'consent': 'true'}
        payload.update(data)
        return self.as_user(user or self.candidate).post(
            reverse('job_apply', args=[offer.pk]), payload, format='multipart',
        )


class OfferTests(Base):
    PAYLOAD = {'title': 'Comptable senior', 'contract_type': 'CDD', 'description': 'Tenue des comptes.'}

    def create(self, user, **extra):
        data = {**self.PAYLOAD, 'deadline': (timezone.now() + timedelta(days=5)).isoformat(), **extra}
        return self.as_user(user).post(reverse('job_org_offers', args=[self.org.pk]), data, format='json')

    def test_publication_by_role(self):
        response = self.create(self.editor)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['status'], 'PUBLISHED')
        self.assertTrue(AuditLog.objects.filter(action='JOB_OFFER_CREATED').exists())
        self.assertTrue(OutboxEvent.objects.filter(event_type='jobs.offer_published').exists())
        for user in (self.analyst, self.stranger, self.other_owner):
            self.assertEqual(self.create(user).status_code, 403)
        self.assertEqual(self.anon.post(reverse('job_org_offers', args=[self.org.pk]), {}).status_code, 401)

    def test_invalid_data(self):
        response = self.create(self.owner, deadline=(timezone.now() - timedelta(days=1)).isoformat(), title='abc')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()), {'deadline', 'title'})
        self.assertEqual(self.create(self.owner, contract_type='ESCLAVE').status_code, 400)

    def test_public_list_and_detail_hide_draft_closed_deadline_and_suspended(self):
        visible = self.offer()
        draft = self.offer(title='Brouillon secret', status='DRAFT')
        expired = self.offer(title='Offre expirée', deadline=timezone.now() - timedelta(days=1))
        response = self.anon.get(reverse('job_offer_list'))
        self.assertEqual([row['id'] for row in response.json()['results']], [str(visible.pk)])
        self.assertNotIn('applications_count', response.json()['results'][0])
        self.assertEqual(self.anon.get(reverse('job_offer_detail', args=[draft.pk])).status_code, 404)
        self.assertFalse(self.anon.get(reverse('job_offer_detail', args=[expired.pk])).json()['is_open'])
        make_suspended(self.org)
        self.assertEqual(self.anon.get(reverse('job_offer_list')).json()['count'], 0)
        self.assertEqual(self.anon.get(reverse('job_offer_detail', args=[visible.pk])).status_code, 404)

    def test_update_close_and_delete_are_scoped_to_the_organization(self):
        offer = self.offer()
        url = reverse('job_org_offer', args=[self.org.pk, offer.pk])
        self.assertEqual(self.as_user(self.analyst).patch(url, {'status': 'CLOSED'}).status_code, 403)
        self.assertEqual(self.as_user(self.editor).patch(url, {'status': 'CLOSED'}).json()['status'], 'CLOSED')
        foreign = reverse('job_org_offer', args=[self.other_org.pk, offer.pk])
        self.assertEqual(self.as_user(self.other_owner).delete(foreign).status_code, 404)
        self.assertEqual(self.as_user(self.owner).delete(url).status_code, 204)
        self.assertEqual(self.anon.get(reverse('job_offer_detail', args=[offer.pk])).status_code, 404)


class ApplicationTests(Base):
    def setUp(self):
        super().setUp()
        self.job = self.offer()

    def cv_url(self, application_id):
        return reverse('job_application_cv', args=[application_id])

    def test_apply_stores_the_cv_privately_with_a_server_name(self):
        response = self.apply(self.job)
        self.assertEqual(response.status_code, 201, response.content)
        application = JobApplication.objects.get()
        self.assertTrue(application.cv.path.startswith(str(settings.PRIVATE_DOCUMENTS_ROOT)))
        self.assertFalse(application.cv.path.startswith(str(settings.MEDIA_ROOT)))
        self.assertNotIn('Prive', application.cv.name)
        self.assertEqual(response.json()['cv_url'], self.cv_url(application.pk))
        self.assertEqual(application.consent_version, JobSettings.get_solo().consent_version)
        mine = self.as_user(self.candidate).get(reverse('job_my_applications')).json()
        self.assertEqual(mine['count'], 1)
        self.assertEqual(self.as_user(self.stranger).get(reverse('job_my_applications')).json()['count'], 0)
        self.assertEqual(self.apply(self.job).json()['code'], 'already_applied')

    def test_apply_refusals(self):
        self.assertEqual(
            self.anon.post(reverse('job_apply', args=[self.job.pk]), {}, format='multipart').status_code, 401,
        )
        self.assertIn('cv', self.apply(self.job, cv=pdf(b'MZ executable')).json())
        self.assertIn('cv', self.apply(self.job, cv=pdf(b'%PDF-1.4 /JavaScript (x)')).json())
        self.assertIn('consent', self.apply(self.job, consent='false').json())
        JobSettings.objects.filter(pk=JobSettings.get_solo().pk).update(cv_max_mb=1)
        self.assertIn('cv', self.apply(self.job, cv=pdf(PDF + b' ' * (1024 * 1024))).json())
        self.assertEqual(self.apply(self.job, user=self.editor).json()['code'], 'cannot_apply_own_organization')
        expired = self.offer(title='Offre expirée', deadline=timezone.now() - timedelta(days=1))
        self.assertEqual(self.apply(expired).json()['code'], 'offer_closed')
        self.assertFalse(JobApplication.objects.exists())

    def test_cv_download_is_reserved_to_candidate_and_authorized_team(self):
        application_id = self.apply(self.job).json()['id']
        url = self.cv_url(application_id)
        own = self.as_user(self.candidate).get(url)
        self.assertEqual(own.status_code, 200)
        self.assertEqual(b''.join(own.streaming_content), PDF)
        self.assertEqual(own['Cache-Control'], 'private, no-store')
        self.assertIn('attachment', own['Content-Disposition'])
        self.assertFalse(AuditLog.objects.filter(action='JOB_CV_DOWNLOADED').exists())
        for user in (self.owner, self.admin):
            response = self.as_user(user).get(url)
            self.assertEqual(response.status_code, 200)
            response.close()
        self.assertEqual(AuditLog.objects.filter(action='JOB_CV_DOWNLOADED').count(), 2)
        for user in (self.editor, self.analyst, self.stranger, self.other_owner):
            self.assertEqual(self.as_user(user).get(url).status_code, 404, user.email)
        self.assertEqual(self.anon.get(url).status_code, 401)
        make_suspended(self.org)
        self.assertEqual(self.as_user(self.owner).get(url).status_code, 404)

    def test_cv_download_with_the_accept_header_sent_by_the_frontend(self):
        """`Accept` exact de `downloadPrivatePdf` : sans type rendu par DRF, la négociation répond 406 avant la vue."""
        url = self.cv_url(self.apply(self.job).json()['id'])
        for user in (self.candidate, self.owner, self.admin):
            response = self.as_user(user).get(url, HTTP_ACCEPT=FRONT_PDF_ACCEPT)
            self.assertEqual(response.status_code, 200, user.email)
            self.assertEqual(response['Content-Type'], 'application/pdf')
            self.assertEqual(b''.join(response.streaming_content), PDF)
        for user in (self.editor, self.analyst, self.stranger, self.other_owner):
            refused = self.as_user(user).get(url, HTTP_ACCEPT=FRONT_PDF_ACCEPT)
            self.assertEqual(refused.status_code, 404, user.email)
            self.assertEqual(refused.json()['code'], 'application_not_found')
        self.assertEqual(self.anon.get(url, HTTP_ACCEPT=FRONT_PDF_ACCEPT).status_code, 401)

    def test_recruiter_list_and_status(self):
        application_id = self.apply(self.job).json()['id']
        url = reverse('job_org_applications', args=[self.org.pk, self.job.pk])
        response = self.as_user(self.admin).get(url)
        self.assertEqual(response.json()['results'][0]['candidate_name'], 'Candide Un')
        for private in ('candidat@example.com', '+243000009901'):
            self.assertNotIn(private, response.content.decode())
        for user in (self.editor, self.analyst, self.candidate, self.other_owner):
            self.assertEqual(self.as_user(user).get(url).status_code, 403, user.email)

        status_url = reverse('job_application_status', args=[application_id])
        for user in (self.candidate, self.editor, self.other_owner):
            self.assertEqual(self.as_user(user).patch(status_url, {'status': 'SELECTED'}).status_code, 404)
        self.assertEqual(self.as_user(self.owner).patch(status_url, {'status': 'WITHDRAWN'}).status_code, 400)
        response = self.as_user(self.owner).patch(status_url, {'status': 'SHORTLISTED'})
        self.assertEqual(response.json()['status'], 'SHORTLISTED')
        self.assertTrue(AuditLog.objects.filter(action='JOB_APPLICATION_STATUS_CHANGED').exists())
        mine = self.as_user(self.candidate).get(reverse('job_my_application', args=[self.job.pk]))
        self.assertEqual(mine.json()['status'], 'SHORTLISTED')

    def test_withdraw_erases_the_cv_and_allows_to_apply_again(self):
        application_id = self.apply(self.job).json()['id']
        path = JobApplication.objects.get().cv.path
        url = reverse('job_application_withdraw', args=[application_id])
        self.assertEqual(self.as_user(self.stranger).post(url).status_code, 404)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.as_user(self.candidate).post(url)
        self.assertEqual((response.json()['status'], response.json()['cv_url']), ('WITHDRAWN', None))
        self.assertFalse(os.path.exists(path))
        listing = self.as_user(self.owner).get(reverse('job_org_applications', args=[self.org.pk, self.job.pk]))
        self.assertEqual(listing.json()['count'], 0)
        self.assertEqual(self.as_user(self.owner).get(self.cv_url(application_id)).status_code, 404)
        self.assertEqual(self.apply(self.job).status_code, 201)

    def test_account_purge_removes_applications_and_files(self):
        self.apply(self.job)
        path = JobApplication.objects.get().cv.path
        with self.captureOnCommitCallbacks(execute=True):
            services.purge_account(self.candidate.pk)
        self.assertFalse(JobApplication.objects.exists())
        self.assertFalse(os.path.exists(path))


class OrganizationFilterTests(Base):
    def test_organization_filter_scopes_and_validates(self):
        mine = self.offer()
        self.offer(title='Brouillon', status='DRAFT')
        other = self.offer(organization_id=self.other_org.pk, title='Autre offre')
        url = reverse('job_offer_list')
        rows = self.anon.get(url, {'organization': str(self.org.pk)}).json()['results']
        self.assertEqual([r['id'] for r in rows], [str(mine.pk)])
        rows = self.anon.get(url, {'organization': str(self.other_org.pk)}).json()['results']
        self.assertEqual([r['id'] for r in rows], [str(other.pk)])
        self.assertEqual(self.anon.get(url, {'organization': 'pas-un-uuid'}).status_code, 400)
