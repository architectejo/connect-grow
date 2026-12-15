"""S-DONNÉES-1 (M1) : filtre anti-actifs des PDF privés (CV, soumissions)."""
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from rest_framework import serializers

from apps.common.private_files import validate_pdf


def pdf(content):
    return SimpleUploadedFile('x.pdf', content, content_type='application/pdf')


class ValidatePdfTests(SimpleTestCase):
    def test_simple_pdf_is_accepted(self):
        digest = validate_pdf(pdf(b'%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n'), 5)
        self.assertEqual(len(digest), 64)

    def test_object_streams_and_active_names_are_refused(self):
        for marker in (b'/ObjStm', b'/EmbeddedFile', b'/AA', b'/URI', b'/SubmitForm', b'/RichMedia', b'/OpenAction', b'/XFA'):
            with self.assertRaises(serializers.ValidationError, msg=marker):
                validate_pdf(pdf(b'%PDF-1.5\n1 0 obj << ' + marker + b' >> endobj\n'), 5)
