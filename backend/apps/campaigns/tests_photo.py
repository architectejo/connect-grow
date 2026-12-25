"""BUG-PHOTO, ECA-11-S0 : photo d'une campagne refusée en 400, ancien fichier effacé après validation."""
from datetime import timedelta

from django.core.files.storage import default_storage
from django.urls import reverse
from django.utils import timezone

from apps.common.factories import make_test_image
from apps.common.testing_images import EditablePhotoContract

from . import services
from .models import Campaign
from .tests import CampaignsBase


class CampaignPhotoTests(EditablePhotoContract, CampaignsBase):
    photo_model, photo_folder = Campaign, 'campaigns'
    audit_action, services_path = 'CAMPAIGN_UPDATED', 'apps.campaigns.services'

    def photo_client(self):
        self.photo_owner = self.ngo_owner
        return self.client_for(self.ngo_owner)

    def create_with(self, image):
        return self.api.post(
            reverse('campaigns-manage'), self.campaign_data(image=image), format='multipart', **self.header())

    def new_record(self):
        return self.create_campaign()

    def record_url(self, campaign):
        return reverse('campaigns-manage-detail', args=[campaign.pk])

    def end(self, campaign):
        Campaign.objects.filter(pk=campaign.pk).update(ends_at=timezone.now() - timedelta(minutes=1))
        services.close_ended()

    def test_a_campaign_closed_by_the_ngo_or_ended_only_accepts_the_removal(self):
        for close in (lambda campaign: services.close(self.ngo_owner, campaign.pk), self.end):
            campaign, name = self.with_photo()
            close(campaign)
            campaign.refresh_from_db()
            with self.subTest(motif=campaign.status_reason):
                self.assertEqual(campaign.status, Campaign.CLOSED)
                self.assert_only_removal_is_accepted(campaign, name, 'campaign_not_editable')

    def test_a_campaign_stopped_by_the_staff_keeps_its_photo_as_evidence(self):
        """Audit du 25/12/2026 : une photo volée ne disparaît pas parce que l'ONG la retire après la suspension."""
        staff = self.staff()

        def suspend_then_close(pk):
            services.staff_suspend(pk, staff, 'photo_volee')
            services.staff_close(pk, staff)

        stops = {
            'suspendue': lambda pk: services.staff_suspend(pk, staff, 'photo_volee'),
            'close par le personnel': lambda pk: services.staff_close(pk, staff),
            'suspendue puis close': suspend_then_close,
        }
        for case, stop in stops.items():
            with self.subTest(cas=case):
                campaign, name = self.with_photo()
                stop(campaign.pk)
                for image in (None, make_test_image()):
                    with self.captureOnCommitCallbacks(execute=True):
                        response = self.patch_photo(campaign, image)
                    self.assertEqual((response.status_code, response.json()['code']), (409, 'campaign_not_editable'))
                self.assert_kept(campaign, name)

    def test_the_removal_is_possible_again_once_the_campaign_is_reinstated(self):
        campaign, name = self.with_photo()
        staff = self.staff()
        services.staff_suspend(campaign.pk, staff, 'verification')
        services.staff_reinstate(campaign.pk, staff)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.patch_photo(campaign, None).status_code, 200)
        self.assertFalse(default_storage.exists(name))

    def test_nobody_deletes_a_campaign_from_the_admin(self):
        """Seul autre chemin qui effacerait la photo d'une campagne suspendue : il reste fermé, même à un superutilisateur."""
        campaign, name = self.with_photo()
        self.client.force_login(self.staff())
        response = self.client.post(reverse('admin:campaigns_campaign_delete', args=[campaign.pk]), {'post': 'yes'})
        self.assertEqual(response.status_code, 403)
        self.assert_kept(campaign, name)
