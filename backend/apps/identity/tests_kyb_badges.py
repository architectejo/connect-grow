"""L1-02 : badges précis (libellé, portée, expiration), historique des décisions, endpoint public, types de pièces."""
import json
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.moderation.models import AuditLog

from . import services
from .models import KycDecision, KycDocument, OrganizationDocumentRequirement
from .tests_verification import IDN, RCCM, REP, VerificationBase, reviewer

NIF = 'NIF'


class KybBadgesTests(VerificationBase):
    def public_url(self, org=None):
        return reverse('organization_public_badges', args=[(org or self.org).pk])

    def test_precise_labels_scope_and_no_global_label_in_public_badges(self):
        OrganizationDocumentRequirement.objects.create(org_type=self.org.org_type, document_type=NIF, position=5)
        who = reviewer()
        self.decide(self.make_doc(RCCM), who)
        self.decide(self.make_doc(NIF), who)
        self.decide(self.make_doc(REP), who)
        self.client.force_authenticate(None)
        response = self.client.get(self.public_url())
        self.assertEqual(response.status_code, 200)
        badges = {b['code']: b for b in response.json()['badges']}
        self.assertEqual(badges['RCCM_VERIFIED']['label'], "Existence juridique vérifiée (RCCM)")
        self.assertEqual(badges['NIF_VERIFIED']['label'], "Identifiant fiscal vérifié (NIF)")
        self.assertEqual(badges['REPRESENTATIVE_VERIFIED']['label'], "Représentant légal vérifié")
        for badge in badges.values():
            self.assertEqual(set(badge), {'code', 'label', 'scope', 'verified_at', 'expires_at'})
            self.assertTrue(badge['scope'] and badge['verified_at'])
        self.assertEqual(set(response.json()), {'organization_id', 'badges'})
        dump = json.dumps(response.json())
        self.assertNotIn('Organisation vérifiée', dump)
        self.assertNotIn('score', dump)

    def test_public_badges_never_expose_numbers_or_files(self):
        self.org.nif = 'A1234567Z'
        self.org.save()
        self.decide(self.make_doc(RCCM), reviewer())
        dump = json.dumps(self.client.get(self.public_url()).json())
        for needle in ('A1234567Z', 'nif"', 'download', '.png', 'file'):
            self.assertNotIn(needle, dump)

    def test_public_badges_unknown_or_hidden_organization_is_404(self):
        import uuid
        self.assertEqual(self.client.get(reverse('organization_public_badges', args=[uuid.uuid4()])).status_code, 404)
        self.org.public_visibility_blocked = True
        self.org.save()
        self.assertEqual(self.client.get(self.public_url()).status_code, 404)

    def test_no_badge_without_validated_document(self):
        self.make_doc(RCCM)
        self.assertEqual(self.client.get(self.public_url()).json()['badges'], [])

    def test_expiry_is_configured_and_expired_badge_disappears(self):
        OrganizationDocumentRequirement.objects.filter(org_type=self.org.org_type, document_type=RCCM).update(validity_months=12)
        doc = self.decide(self.make_doc(RCCM), reviewer())
        self.assertIsNotNone(doc.expires_at)
        self.assertGreater(doc.expires_at, timezone.now() + timedelta(days=300))
        self.assertEqual([c['code'] for c in self.claims()], ['RCCM_VERIFIED'])
        self.assertTrue(self.client.get(self.public_url()).json()['badges'][0]['expires_at'])
        KycDocument.objects.filter(pk=doc.pk).update(expires_at=timezone.now() - timedelta(days=1))
        self.assertEqual(self.claims(), [])
        self.assertEqual(self.client.get(self.public_url()).json()['badges'], [])

    def test_no_expiry_when_not_configured(self):
        doc = self.decide(self.make_doc(RCCM), reviewer())
        self.assertIsNone(doc.expires_at)

    def test_set_requirement_validity_service(self):
        from rest_framework.exceptions import ValidationError
        org_type = self.org.org_type
        actor = reviewer()
        for bad in (0, -1, 121, 1.5, '12', True):
            with self.assertRaises(ValidationError):
                services.set_requirement_validity(org_type, RCCM, bad)
        with self.assertRaises(ValidationError):
            services.set_requirement_validity(org_type, 'INCONNUE', 12)
        with self.assertRaises(ValidationError):  # jamais de création d'exigence
            services.set_requirement_validity(org_type, NIF, 12)
        self.assertFalse(OrganizationDocumentRequirement.objects.filter(org_type=org_type, document_type=NIF).exists())
        self.assertFalse(AuditLog.objects.filter(action='KYC_VALIDITY_CHANGED').exists())

        before = OrganizationDocumentRequirement.objects.filter(org_type=org_type).count()
        self.assertTrue(services.set_requirement_validity(org_type, RCCM, 12, actor=actor))
        self.assertFalse(services.set_requirement_validity(org_type, RCCM, 12, actor=actor))  # idempotent
        self.assertEqual(OrganizationDocumentRequirement.objects.filter(org_type=org_type).count(), before)
        self.assertEqual(AuditLog.objects.filter(action='KYC_VALIDITY_CHANGED').count(), 1)
        self.assertIn('old=None; new=12', AuditLog.objects.get(action='KYC_VALIDITY_CHANGED').details)
        self.assertTrue(services.set_requirement_validity(org_type, RCCM, None))
        self.assertIsNone(OrganizationDocumentRequirement.objects.get(org_type=org_type, document_type=RCCM).validity_months)

    def test_nif_type_accepted_only_when_required(self):
        response = self.post_doc(self.owner, NIF)
        self.assertEqual(response.status_code, 400)
        OrganizationDocumentRequirement.objects.create(org_type=self.org.org_type, document_type=NIF, position=5)
        self.assertEqual(self.post_doc(self.owner, NIF).status_code, 201)


class KybHistoryTests(VerificationBase):
    def url(self):
        return reverse('organization_verification_history', args=[self.org.pk])

    def test_decisions_are_recorded_audited_and_listed_for_the_owner(self):
        who = reviewer()
        doc = self.decide(self.make_doc(RCCM), who)
        self.decide(doc, who, 'REFUSE', 'Document périmé')  # révocation
        refused = self.decide(self.make_doc(IDN), who, 'REFUSE', 'Illisible')
        self.assertEqual(
            list(KycDecision.objects.order_by('created_at').values_list('decision', 'document_type')),
            [('VALIDE', RCCM), ('REVOQUE', RCCM), ('REFUSE', IDN)],
        )
        self.assertTrue(AuditLog.objects.filter(action='KYC_REVOKED', target_id=doc.pk).exists())
        self.assertTrue(AuditLog.objects.filter(action='KYC_REFUSE', target_id=refused.pk).exists())
        self.client.force_authenticate(self.owner)
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        rows = response.json()['results']
        self.assertEqual(len(rows), 3)
        self.assertEqual(set(rows[0]), {'id', 'document_type', 'document_type_label', 'decision', 'reason', 'decided_at', 'expires_at'})
        self.assertIn('Illisible', {r['reason'] for r in rows})

    def test_history_survives_document_replacement(self):
        who = reviewer()
        refused = self.decide(self.make_doc(RCCM), who, 'REFUSE', 'Flou')
        self.assertEqual(self.post_doc(self.owner, RCCM).status_code, 201)
        self.assertFalse(KycDocument.objects.filter(pk=refused.pk).exists())
        self.assertEqual(KycDecision.objects.filter(organization=self.org).count(), 1)

    def test_history_denied_to_anonymous_analyst_and_outsider(self):
        self.assertEqual(self.client.get(self.url()).status_code, 401)
        for user in (self.outsider, self.analyst, self.editor):
            self.client.force_authenticate(user)
            self.assertIn(self.client.get(self.url()).status_code, (403, 404), user.email)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get(self.url()).status_code, 200)

    def test_decision_endpoint_requires_review_permission(self):
        doc = self.make_doc(RCCM)
        url = reverse('kyc_decision', args=[doc.pk])
        self.client.force_authenticate(reviewer('norights', perm=False))
        self.assertEqual(self.client.post(url, {'decision': 'VALIDE'}).status_code, 403)
        self.client.force_authenticate(reviewer('okrev'))
        self.assertEqual(self.client.post(url, {'decision': 'REFUSE'}).status_code, 400)  # motif requis
        self.assertEqual(self.client.post(url, {'decision': 'VALIDE'}).status_code, 200)

    def test_decision_notifies_the_requester(self):
        from apps.notifications.models import Notification
        from apps.platform_core.services import dispatch_due
        self.decide(self.make_doc(RCCM), reviewer())
        dispatch_due()
        self.assertTrue(Notification.objects.filter(user=self.owner).exists())
