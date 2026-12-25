"""BUG-PHOTO, ECA-11-S0 : photo d'une campagne refusée en 400, ancien fichier effacé après validation."""
from django.urls import reverse

from apps.common.testing_images import EditablePhotoContract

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

    def test_a_closed_or_suspended_campaign_only_accepts_the_removal(self):
        for status in (Campaign.CLOSED, Campaign.SUSPENDED):
            with self.subTest(status=status):
                campaign, name = self.with_photo()
                Campaign.objects.filter(pk=campaign.pk).update(status=status)
                self.assert_only_removal_is_accepted(campaign, name, 'campaign_not_editable')
