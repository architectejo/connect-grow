"""BUG-PHOTO : photo d'un événement refusée en 400, ancien fichier effacé après validation de la transaction."""
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.common.testing_images import EditablePhotoContract

from .models import Event
from .tests import EventsBase


class EventPhotoTests(EditablePhotoContract, EventsBase):
    photo_model, photo_folder = Event, 'events'
    audit_action, services_path = 'EVENT_UPDATED', 'apps.events.services'

    def photo_client(self):
        self.photo_owner = self.owner
        return self.client_for(self.owner)

    def create_with(self, image):
        _, header = self.organizer()
        return self.api.post(reverse('events-manage'), self.event_data(image=image), format='multipart', **header)

    def new_record(self):
        return self.create_event()

    def record_url(self, event):
        return reverse('events-manage-detail', args=[event.pk])

    def test_a_cancelled_or_past_event_only_accepts_the_removal(self):
        cancelled, past = self.with_photo(), self.with_photo()
        self.assertEqual(self.api.post(reverse('events-cancel', args=[cancelled[0].pk])).status_code, 200)
        yesterday = timezone.now() - timedelta(days=1)
        Event.objects.filter(pk=past[0].pk).update(starts_at=yesterday - timedelta(hours=2), ends_at=yesterday)
        for event, name in (cancelled, past):
            self.assert_only_removal_is_accepted(event, name, 'event_not_editable')
