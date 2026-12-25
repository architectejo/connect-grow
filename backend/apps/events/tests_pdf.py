"""ECA-05a : billets en PDF (critères CA-1 à CA-8 du plan ECA-05)."""
import base64
import re
import zlib
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas

from . import pdf, services
from .models import Event, Ticket, TicketOrder, TicketType
from .tests import EventsBase

ACCEPT = 'application/pdf, application/json'
LOCMEM_CACHE = {alias: {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': f'pdf-{alias}'}
                for alias in ('default', 'shared')}
MASKS = (
    lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3,
    lambda r, c: (r // 2 + c // 3) % 2, lambda r, c: r * c % 2 + r * c % 3,
    lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2,
)


def page_contents(raw):
    """Contenu décompressé de chaque page."""
    contents = []
    for match in re.finditer(rb'<<([^<>]*/Length (\d+)[^<>]*)>>\s*stream\r?\n', raw):
        header, body = match[1], raw[match.end():match.end() + int(match[2])]
        if b'ASCII85Decode' in header:
            body = base64.a85decode(body.strip().removesuffix(b'~>'))
        if b'FlateDecode' in header:
            body = zlib.decompress(body)
        if b' Tj' in body:
            contents.append(body.decode('latin-1'))
    return contents


def qr_grid(content):
    """Modules noirs relus dans les rectangles tracés sur la page : ce que la caméra voit."""
    rects = [tuple(map(float, r)) for r in re.findall(r'([\d.]+) ([\d.]+) ([\d.]+) ([\d.]+) re\b', content)]
    left, bottom, top = min(r[0] for r in rects), min(r[1] for r in rects), max(r[1] + r[3] for r in rects)
    count = round((top - bottom) / rects[0][3])
    side = (top - bottom) / count
    grid = [[False] * count for _ in range(count)]
    for x, y, width, _height in rects:
        row, start = count - 1 - round((y - bottom) / side), round((x - left) / side)
        for col in range(start, start + round(width / side)):
            grid[row][col] = True
    return grid, top - bottom


def read_qr(grid):
    """Lecteur indépendant de l'encodeur, limité au cas du billet : version 5, correction M, mode octet."""
    size = len(grid)
    assert size == 37, size
    bits = [grid[8][c] for c in (0, 1, 2, 3, 4)]
    level, mask = (int(''.join(str(int(b)) for b in part), 2) for part in (bits[:2], bits[2:]))
    level, mask = level ^ 0b10, mask ^ 0b101  # masque fixe de l'information de format (101010000010010)
    assert level == 0b00, level  # M

    def reserved(r, c):
        return ((r < 9 and c < 9) or (r < 9 and c >= size - 8) or (r >= size - 8 and c < 9) or r == 6 or c == 6
                or (28 <= r <= 32 and 28 <= c <= 32))
    stream, upward, col = [], True, size - 1
    while col > 0:
        col -= col == 6
        for r in (range(size - 1, -1, -1) if upward else range(size)):
            stream += [grid[r][c] ^ (MASKS[mask](r, c) == 0) for c in (col, col - 1) if not reserved(r, c)]
        upward, col = not upward, col - 2
    words = [int(''.join(str(int(b)) for b in stream[i:i + 8]), 2) for i in range(0, 86 * 8, 8)]
    data = ''.join(f'{word:08b}' for word in words[0::2] + words[1::2])  # deux blocs de 43 octets entrelacés
    assert data[:4] == '0100', data[:4]
    length = int(data[4:12], 2)
    return bytes(int(data[12 + 8 * i:20 + 8 * i], 2) for i in range(length)).decode()


class PdfBase(EventsBase):
    def download(self, target, user=None, client=None, accept=ACCEPT):
        name = 'events-ticket-pdf' if isinstance(target, Ticket) else 'events-order-pdf'
        return (client or self.client_for(user or self.fan)).get(reverse(name, args=[target.pk]), HTTP_ACCEPT=accept)

    def pages(self, target):
        response = self.download(target)
        self.assertEqual(response.status_code, 200, response.content[:300])
        return page_contents(response.content)

    def drawn(self, target):
        """Lignes de texte tracées : `[(texte, y)]`."""
        lines, original = [], Canvas.drawString

        def record(canvas, x, y, text, *args, **kwargs):
            lines.append((text, y))
            return original(canvas, x, y, text, *args, **kwargs)
        with mock.patch.object(Canvas, 'drawString', record):
            self.assertEqual(self.download(target).status_code, 200)
        return lines

    def text(self, target):
        return '\n'.join(line for line, _ in self.drawn(target))

    def assert_no_valid_ticket(self, *targets):
        for target in targets:
            response = self.download(target)
            self.assertEqual((response.status_code, response.json()['code']), (409, 'no_valid_ticket'))


class DownloadTests(PdfBase):
    def setUp(self):
        super().setUp()
        start = timezone.now() + timedelta(hours=2)  # les scans sont déjà ouverts
        self.event = self.create_event(starts_at=start.isoformat(), ends_at=(start + timedelta(hours=3)).isoformat())
        self.kind = self.add_type(self.event)
        self.order = self.paid_ticket(self.kind)
        self.ticket = self.order.tickets.get()

    def test_the_holder_receives_the_file(self):  # CA-1
        names = {self.ticket: f'billet-{self.ticket.code}.pdf', self.order: f'billets-{str(self.order.pk)[:8]}.pdf'}
        for target, name in names.items():
            with self.subTest(name=name):
                response = self.download(target)
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.content.startswith(b'%PDF-'))
                self.assertEqual(
                    [response[h] for h in ('Content-Type', 'Content-Disposition', 'Cache-Control',
                                           'X-Content-Type-Options')],
                    ['application/pdf', f'attachment; filename="{name}"', 'private, no-store', 'nosniff'])

    def test_the_qr_code_is_the_token_of_the_screen_and_opens_the_door(self):  # CA-2
        shown = self.client_for(self.fan).get(reverse('events-ticket-detail', args=[self.ticket.pk])).json()['qr_token']
        grid, size = qr_grid(self.pages(self.ticket)[0])
        self.assertGreaterEqual(size, 50 * mm)
        self.assertEqual(read_qr(grid), shown)
        self.assertEqual(self.scan(self.event, read_qr(grid)).json()['result'], 'accepted')

    def test_nobody_else_receives_it(self):  # CA-3
        for user in (self.fan2, self.owner, self.editor, self.analyst):
            for target in (self.ticket, self.order):
                with self.subTest(user=user.email, target=type(target).__name__):
                    response = self.download(target, user=user)
                    self.assertEqual((response.status_code, response.json()['code']), (404, 'not_found'))
        for target in (self.ticket, self.order):
            response = self.download(target, client=self.anon)
            self.assertEqual((response.status_code, response.json()['code']), (401, 'not_authenticated'))

    def test_a_used_ticket_is_refused(self):  # CA-4
        self.scan(self.event, self.token(self.ticket))
        self.assert_no_valid_ticket(self.ticket, self.order)

    def test_a_cancelled_event_is_refused(self):  # CA-4
        self.client_for(self.owner).post(reverse('events-cancel', args=[self.event.pk]))
        self.assertEqual(Ticket.objects.get().status, Ticket.CANCELLED)
        self.assert_no_valid_ticket(self.ticket, self.order)

    def test_a_refunded_order_is_refused(self):  # CA-4
        services.on_refund_changed({'purpose_type': 'ticket', 'purpose_id': str(self.order.pk),
                                    'refund_status': 'REFUNDED', 'is_full': True})
        self.assert_no_valid_ticket(self.ticket, self.order)

    def test_a_pending_order_is_refused(self):  # CA-4
        pending = TicketOrder.objects.get(pk=self.buy(self.kind).json()['id'])
        self.assertEqual(pending.status, TicketOrder.PENDING_PAYMENT)
        self.assert_no_valid_ticket(pending)

    def test_only_the_valid_tickets_of_an_order_are_printed(self):  # CA-5
        order = self.paid_ticket(self.kind, quantity=3)
        used, *valid = order.tickets.order_by('sequence')
        for ticket in (used, *valid):  # émis à des instants distincts : les pages suivent le rang, pas la date
            Ticket.objects.filter(pk=ticket.pk).update(created_at=order.created_at + timedelta(seconds=ticket.sequence))
        self.scan(self.event, self.token(used))
        pages = self.pages(order)
        self.assertEqual(len(pages), 2)
        self.assertEqual([read_qr(qr_grid(page)[0]) for page in pages], [self.token(ticket) for ticket in valid])
        text = self.text(order)
        self.assertIn("Billet 2 sur 3", text)
        self.assertIn("Billet 3 sur 3", text)
        self.assertNotIn("Billet 1 sur 3", text)

    def test_the_file_says_nothing_about_its_holder(self):  # CA-6
        get_user_model().objects.filter(pk=self.fan.pk).update(phone='+243810009876')
        raw = self.download(self.ticket).content
        content = page_contents(raw)[0]
        self.assertIn(self.ticket.code, content)  # témoin : le texte est bien lisible dans le contenu décompressé
        self.assertIn("Salle Exemple", content)
        token = self.token(self.ticket)
        secrets = (token, self.ticket.pk.hex, str(self.ticket.pk), token.split('.')[2], 'CPT1', 'Zorglub',
                   'fan@example.com', '810009876', '10.00', 'USD')
        for secret in secrets:
            with self.subTest(secret=secret[:8]):
                self.assertNotIn(secret, content)
                self.assertNotIn(secret.encode(), raw)
        self.assertNotIn(self.ticket.code.encode(), raw)  # ni dans les métadonnées
        self.assertIn(b'/Title (Billet Connecte+)', raw)

    def test_the_page_carries_the_useful_information(self):
        Event.objects.filter(pk=self.event.pk).update(address='12, avenue de la Démo')
        text = self.text(self.ticket)
        for expected in (self.event.title, "Salle Exemple", "12, avenue de la Démo", "Organisateur : Atelier Démo",
                         f"{self.commune.name}, {self.city.name}", "Type de billet : Standard", self.ticket.code,
                         "Billet 1 sur 1", f"{timezone.localtime(self.event.starts_at):%H:%M}", *pdf.WARNINGS):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)
        self.assertNotIn("Reporté", text)

    def test_a_postponed_event_shows_both_dates_with_the_same_token(self):  # CA-7
        before = read_qr(qr_grid(self.pages(self.ticket)[0])[0])
        old, new = timezone.localtime(self.event.starts_at), timezone.localtime(self.event.starts_at) + timedelta(days=40)
        response = self.client_for(self.owner).post(reverse('events-postpone', args=[self.event.pk]), {
            'starts_at': new.isoformat(), 'ends_at': (new + timedelta(hours=2)).isoformat()}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        lines = [line for line, _ in self.drawn(self.ticket)]
        self.assertIn("Reporté", lines)
        previous = next(line for line in lines if line.startswith("Ancienne date"))
        self.assertIn(pdf._moment(old), previous)
        self.assertTrue(any(pdf._moment(new) in line for line in lines), lines)
        self.assertEqual(read_qr(qr_grid(self.pages(self.ticket)[0])[0]), before)

    def test_an_ended_event_still_gives_its_unused_ticket(self):
        now = timezone.now()
        Event.objects.filter(pk=self.event.pk).update(starts_at=now - timedelta(days=2), ends_at=now - timedelta(days=1))
        self.assertEqual(self.download(self.ticket).status_code, 200)

    def test_markup_accents_and_emoji_are_harmless(self):  # CA-8
        title = '<font color="red">Fête</font> na mɔ́kɔlɔ ya ɛlɛngɛ 🎉 & co'
        Event.objects.filter(pk=self.event.pk).update(title=title)
        self.assertIn('<font color="red">Fête</font> na mókolo ya elenge & co',
                      ' '.join(line for line, _ in self.drawn(self.ticket)))
        self.assertIn('<font color="red">F', self.pages(self.ticket)[0])

    def test_the_longest_texts_never_reach_the_qr_code(self):
        Event.objects.filter(pk=self.event.pk).update(
            title='W' * 150, venue_name='Grande salle ' * 11, address='W' * 255, status=Event.POSTPONED,
            previous_starts_at=self.event.starts_at, ends_at=self.event.starts_at + timedelta(days=3))
        TicketType.objects.filter(pk=self.kind.pk).update(name='W' * 60)
        type(self.org).objects.filter(pk=self.org.pk).update(name='W' * 150)
        quiet = 4 * pdf.QR_SIZE / 37
        for line, y in self.drawn(self.ticket):
            with self.subTest(line=line[:30]):
                self.assertTrue(y > pdf.QR_BOTTOM + pdf.QR_SIZE + quiet or pdf.MARGIN / 2 < y < pdf.QR_BOTTOM - quiet, y)
                self.assertLessEqual(pdf.pdfmetrics.stringWidth(line, pdf.REGULAR, 7), pdf.WIDTH - 2 * pdf.MARGIN)

    @override_settings(CACHES=LOCMEM_CACHE)  # le cache de test ne compte rien
    def test_the_limit_is_per_account_and_shared_by_both_routes(self):
        other = self.paid_ticket(self.kind, user=self.fan2)
        with mock.patch('apps.events.views.TicketPdfThrottle.rate', '2/hour'):
            self.assertEqual([self.download(t).status_code for t in (self.ticket, self.order)], [200, 200])
            refused = self.download(self.ticket)
            self.assertEqual((refused.status_code, refused.json()['code']), (429, 'throttled'))
            self.assertIn('Retry-After', refused)
            self.assertEqual(self.download(other, user=self.fan2).status_code, 200)

    def test_the_accept_header_of_the_contract(self):
        self.assertEqual(self.download(self.ticket, accept='application/pdf').status_code, 406)
        self.assertEqual(self.download(self.ticket, accept='*/*').status_code, 200)

    def test_an_event_with_tickets_never_enters_the_trash(self):  # cohérence avec ECA-06-S7
        response = self.client_for(self.owner).post(reverse('events-trash', args=[self.event.pk]))
        self.assertEqual((response.status_code, response.json()['code']), (409, 'event_has_orders'))
        # Même forcé en base, le billet reste à son détenteur, à l'écran comme en PDF.
        Event.objects.filter(pk=self.event.pk).update(deleted_at=timezone.now())
        detail = self.client_for(self.fan).get(reverse('events-ticket-detail', args=[self.ticket.pk]))
        self.assertEqual((detail.status_code, self.download(self.ticket).status_code), (200, 200))


class PrintableTests(SimpleTestCase):
    def test_characters_missing_from_the_font(self):
        cases = {
            'Ɛlɛngɛ Ɔyo': 'Elenge Oyo', 'Été à Kinshasa, œuvre': 'Été à Kinshasa, œuvre', '🎉': '', 'a\n\tb': 'a b',
            'mɔ́kɔlɔ': 'mókolo', '12\u202f000': '12 000', None: '', 'L’été «\u00a0ici\u00a0»': 'L’été « ici »',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(pdf.printable(raw), expected)
