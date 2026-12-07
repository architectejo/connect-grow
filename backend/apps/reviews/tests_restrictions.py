"""L1-19-B2 : `REVIEW_REPLY_BLOCK` retire `review.reply` aux membres de l'organisation (ADR 0011 §4.2, contrat L1-17 §2.2).

Le refus est `403 DENY_RESTRICTION` + `measure` pour un membre qui détient la capacité ; `DENY_PERMISSION` (rôle d'abord)
pour un analyste ; `not_seller` pour un étranger. Les autres mesures n'ont aucun effet ici."""
from apps.identity.models import User
from apps.identity.testing import lift_all, make_suspended
from apps.moderation.models import AuditLog

from . import services
from .tests_contexts import ADMIN, ANALYST, EDITOR, OWNER, ContextReviewBase

DENIAL = {
    'detail': "Cette action est actuellement restreinte pour cette organisation.", 'code': 'DENY_RESTRICTION',
    'measure': 'REVIEW_REPLY_BLOCK',
}


class ReviewReplyBlockTests(ContextReviewBase):
    def test_members_with_the_capability_receive_the_restriction_refusal(self):
        make_suspended(self.org, measure='REVIEW_REPLY_BLOCK')
        for role in (OWNER, ADMIN, EDITOR):
            review = self.org_review(user=User.objects.create_user(
                email=f'buyer-{role}@example.com', password='x', full_name='Acheteur',
            ))
            response = self.reply(self.members[role], review)
            with self.subTest(role=role):
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), DENIAL)
                review.refresh_from_db()
                self.assertFalse(review.reply_content)
                self.assertFalse(services.can_reply(review, self.members[role]))
        self.assertFalse(AuditLog.objects.filter(action='REVIEW_REPLIED').exists())

    def test_the_role_comes_first_and_a_stranger_learns_nothing(self):
        make_suspended(self.org, measure='REVIEW_REPLY_BLOCK')
        review = self.org_review()
        response = self.reply(self.members[ANALYST], review)
        self.assertEqual((response.status_code, response.json()['code']), (403, 'DENY_PERMISSION'))
        self.assertNotIn('measure', response.json())
        for user in (self.other, self.buyer):
            response = self.reply(user, review)
            self.assertEqual(response.json()['code'], 'not_seller')
            self.assertNotIn('measure', response.json())

    def test_the_batch_reader_matches_the_single_check(self):
        review = self.org_review()
        key = (review.seller_context_type, review.seller_context_id)
        self.assertIn(key, services.get_reply_contexts(self.members[EDITOR]))
        make_suspended(self.org, measure='REVIEW_REPLY_BLOCK')
        for role in (OWNER, ADMIN, EDITOR):
            self.assertNotIn(key, services.get_reply_contexts(self.members[role]))
            self.assertEqual(
                key in services.get_reply_contexts(self.members[role]), services.can_reply(review, self.members[role]),
            )

    def test_another_measure_leaves_the_reply_open_and_lifting_reopens_it(self):
        make_suspended(self.org, measure='PUBLICATION_BLOCK')
        self.assertEqual(self.reply(self.members[EDITOR], self.org_review()).status_code, 200)
        lift_all(self.org)
        make_suspended(self.org, measure='REVIEW_REPLY_BLOCK')
        self.assertEqual(self.reply(self.members[EDITOR], self.org_review()).status_code, 403)
        lift_all(self.org)
        self.assertEqual(self.reply(self.members[EDITOR], self.org_review()).status_code, 200)
