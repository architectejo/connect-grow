"""BUG-JOB-VERROU : un changement de statut par le recruteur n'écrase jamais un retrait simultané du candidat."""
from unittest import mock

from django.urls import reverse

from apps.moderation.models import AuditLog
from apps.platform_core.models import OutboxEvent

from . import services
from .models import JobApplication
from .tests import Base


class WithdrawalRaceTests(Base):
    """Une seule connexion : le retrait concurrent est simulé à l'instant voulu, en respectant le verrou de ligne."""

    def setUp(self):
        super().setUp()
        self.job = self.offer()
        self.application = JobApplication.objects.get(pk=self.apply(self.job).json()['id'])

    def shortlist(self):
        return self.as_user(self.owner).patch(
            reverse('job_application_status', args=[self.application.pk]), {'status': 'SHORTLISTED'})

    def withdraw(self):
        services.withdraw(self.candidate, self.application.pk)

    def assert_no_trace_of_a_change(self):
        self.assertFalse(AuditLog.objects.filter(action='JOB_APPLICATION_STATUS_CHANGED').exists())
        self.assertFalse(OutboxEvent.objects.filter(event_type='jobs.application_status_changed').exists())

    def test_withdrawal_between_the_read_and_the_write(self):
        """Juste avant l'écriture du statut, le candidat se retire : il ne passe que si la ligne n'est pas verrouillée."""
        real_save, free_lock, attempts = JobApplication.save, self.application.lock_seq, []

        def save(application, *args, **kwargs):
            if not attempts:
                locked = JobApplication.objects.get(pk=application.pk).lock_seq > free_lock
                attempts.append('bloqué' if locked else 'passé')
                if not locked:
                    self.withdraw()
            real_save(application, *args, **kwargs)

        with mock.patch.object(JobApplication, 'save', save):
            response = self.shortlist()
        self.application.refresh_from_db()
        if attempts == ['passé']:
            self.assertEqual(self.application.status, 'WITHDRAWN', "le retrait du candidat a été écrasé")
        self.assertEqual((attempts, response.status_code, self.application.status), (['bloqué'], 200, 'SHORTLISTED'))
        self.withdraw()  # le retrait qui attendait le verrou passe ensuite, et l'emporte
        self.application.refresh_from_db()
        self.assertEqual((self.application.status, self.application.cv.name), ('WITHDRAWN', ''))

    def test_withdrawal_committed_while_the_recruiter_waits_for_the_lock(self):
        """L'état est relu sous le verrou. Sur une seule connexion, le refus annule aussi le retrait simulé : seules la
        réponse et l'absence de trace se vérifient ici."""
        real_lock, calls = services.lock_row, []

        def lock_row(model, pk, **kwargs):
            calls.append(model)
            if len(calls) == 1:
                self.withdraw()
            real_lock(model, pk, **kwargs)

        with mock.patch.object(services, 'lock_row', lock_row):
            response = self.shortlist()
        self.assertEqual((response.status_code, response.json()['code']), (409, 'application_withdrawn'))
        self.assert_no_trace_of_a_change()

    def test_application_purged_while_the_recruiter_waits_for_the_lock(self):
        real_lock = services.lock_row

        def lock_row(model, pk, **kwargs):
            services.purge_account(self.candidate.pk)
            real_lock(model, pk, **kwargs)

        with mock.patch.object(services, 'lock_row', lock_row):
            response = self.shortlist()
        self.assertEqual((response.status_code, response.json()['code']), (404, 'application_not_found'))
        self.assert_no_trace_of_a_change()

    def test_an_unauthorized_account_never_takes_the_lock(self):
        for user in (self.editor, self.other_owner, self.candidate):
            response = self.as_user(user).patch(
                reverse('job_application_status', args=[self.application.pk]), {'status': 'SELECTED'})
            self.assertEqual(response.status_code, 404, user.email)
        self.assertEqual(
            JobApplication.objects.get(pk=self.application.pk).lock_seq, self.application.lock_seq)
