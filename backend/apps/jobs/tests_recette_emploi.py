"""Recette QA-L2 : offre d'emploi, candidature avec CV privé, suivi, retrait."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.platform_core.testing import dispatch_outbox_now

from . import tests as base
from .models import JobApplication


class JobJourneyTests(base.Base):
    def test_QAL2_visitor_candidate_recruiter(self):
        offer = self.offer()
        listing = self.anon.get(reverse('job_offer_list'))
        self.assertEqual(listing.json()['count'], 1)
        self.assertEqual(self.anon.get(reverse('job_offer_detail', args=[offer.pk])).status_code, 200)
        self.assertEqual(self.anon.post(reverse('job_apply', args=[offer.pk]), {}, format='multipart').status_code, 401)

        created = self.apply(offer)
        self.assertEqual(created.status_code, 201, created.content)
        self.assertEqual(self.apply(offer).json()['code'], 'already_applied')
        self.assertEqual(JobApplication.objects.count(), 1)
        cv_url = created.json()['cv_url']

        for client in (self.anon, self.as_user(self.stranger), self.as_user(self.other_owner),
                       self.as_user(self.editor), self.as_user(self.analyst)):
            self.assertIn(client.get(cv_url).status_code, (401, 403, 404))
        received = self.as_user(self.owner).get(reverse('job_org_applications', args=[self.org.pk, offer.pk]))
        self.assertEqual(received.status_code, 200, received.content)
        text = received.content.decode()
        self.assertNotIn('candidat@example.com', text)
        self.assertNotIn('+243000009901', text)
        download = self.as_user(self.admin).get(cv_url)
        self.assertEqual(download.status_code, 200)
        self.assertTrue(b''.join(download.streaming_content).startswith(b'%PDF-'))
        self.assertNotIn('Mon CV', download['Content-Disposition'])

        application = JobApplication.objects.get()
        url = reverse('job_application_status', args=[application.pk])
        self.assertEqual(self.as_user(self.owner).patch(url, {'status': 'INTERVIEW'}, format='json').status_code, 200)
        self.assertEqual(self.as_user(self.candidate).patch(url, {'status': 'SELECTED'}, format='json').status_code, 404)
        mine = self.as_user(self.candidate).get(reverse('job_my_applications')).json()
        self.assertEqual(mine['results'][0]['status'], 'INTERVIEW')
        dispatch_outbox_now()

        withdrawn = self.as_user(self.candidate).post(reverse('job_application_withdraw', args=[application.pk]))
        self.assertEqual(withdrawn.status_code, 200)
        self.assertIsNone(withdrawn.json()['cv_url'])
        self.assertEqual(self.as_user(self.owner).get(cv_url).status_code, 404)
        self.assertEqual(self.as_user(self.owner).patch(url, {'status': 'SELECTED'}, format='json').status_code, 409)

    def test_QAL2_bad_cv_and_missing_consent(self):
        offer = self.offer()
        cases = {
            'not_pdf': base.pdf(b'MZ\x90\x00 executable'),
            'active': base.pdf(b'%PDF-1.4\n1 0 obj<</OpenAction<</S/JavaScript/JS(app.alert(1))>>>>endobj\n%%EOF'),
            'too_big': SimpleUploadedFile('cv.pdf', base.PDF + b'0' * (5 * 1024 * 1024), content_type='application/pdf'),
            'empty': SimpleUploadedFile('cv.pdf', b'', content_type='application/pdf'),
        }
        for label, cv in cases.items():
            response = self.apply(offer, cv=cv)
            self.assertEqual(response.status_code, 400, (label, response.content))
        self.assertEqual(self.apply(offer, consent='false').status_code, 400)
        self.assertEqual(JobApplication.objects.count(), 0)
