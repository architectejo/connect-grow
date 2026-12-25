"""Billets en PDF (ECA-05a) : une page A5 par billet, produite en mémoire à la demande, jamais écrite sur disque.

Le fichier est un titre au porteur : ni nom, ni téléphone, ni e-mail, ni prix. Le jeton n'y figure que dans le QR, et
c'est celui de l'écran. Le texte de l'organisateur est tracé tel quel (`drawString`) ; ne jamais utiliser `Paragraph`,
qui interprète un balisage (CVE-2023-33733).
"""
import io
import unicodedata

from django.utils import timezone, translation
from django.utils.formats import date_format
from reportlab.graphics.barcode import qrencoder
from reportlab.lib.pagesizes import A5
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from apps.catalog import services as catalog_services
from apps.identity import services as identity_services

from . import tokens
from .models import Event

DOCUMENT_TITLE = "Billet Connecte+"
WARNINGS = (
    "Ne partagez pas ce billet : seule la première présentation est acceptée.",
    "La validité est contrôlée à l'entrée.",
)
REGULAR, BOLD = 'Vera', 'VeraBd'  # polices livrées avec ReportLab
for _name in (REGULAR, BOLD):
    pdfmetrics.registerFont(TTFont(_name, f'{_name}.ttf'))

WIDTH, HEIGHT = A5
MARGIN = 12 * mm
QR_SIZE = 55 * mm  # modules seuls ; la marge blanche de 4 modules s'y ajoute
QR_BOTTOM = 40 * mm
LINGALA = str.maketrans({'ɛ': 'e', 'Ɛ': 'E', 'ɔ': 'o', 'Ɔ': 'O'})


def printable(text) -> str:
    """Texte réduit aux caractères de la police : lettre de base si l'accent manque, sinon caractère retiré."""
    glyphs = pdfmetrics.getFont(REGULAR).face.charToGlyph
    kept = []
    for char in unicodedata.normalize('NFC', ' '.join(str(text or '').translate(LINGALA).split())):
        kept += [char] if ord(char) in glyphs else [c for c in unicodedata.normalize('NFKD', char) if ord(c) in glyphs]
    return ' '.join(''.join(kept).split())


def _wrap(text, font, size, max_lines) -> list:
    """Lignes tenant dans la page ; un mot trop long est coupé, le surplus remplacé par des points de suspension."""
    text, width, lines = printable(text), WIDTH - 2 * MARGIN, []
    for line in simpleSplit(text, font, size, width) if text else ():
        while pdfmetrics.stringWidth(line, font, size) > width:
            cut = len(line) - 1
            while pdfmetrics.stringWidth(line[:cut], font, size) > width:
                cut -= 1
            lines.append(line[:cut])
            line = line[cut:]
        lines.append(line)
    if len(lines) > max_lines:
        last = lines[max_lines - 1]
        while pdfmetrics.stringWidth(f'{last}…', font, size) > width:
            last = last[:-1]
        lines = [*lines[:max_lines - 1], f'{last}…']
    return lines


def _moment(value) -> str:
    value = timezone.localtime(value)
    return f"{date_format(value, 'l j F Y')} à {date_format(value, 'H:i')}"


def _schedule(event) -> str:
    starts, ends = timezone.localtime(event.starts_at), timezone.localtime(event.ends_at)
    if starts.date() == ends.date():
        return f"{_moment(starts)}, jusqu'à {date_format(ends, 'H:i')}"
    return f"Du {_moment(starts)} au {_moment(ends)}"


def _draw_qr(canvas, token):
    code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    code.addData(qrencoder.QR8bitByte(token))
    code.make()
    count = code.getModuleCount()
    side, left = QR_SIZE / count, (WIDTH - QR_SIZE) / 2
    path = canvas.beginPath()  # un seul tracé : un rectangle par module serait très lent
    for row in range(count):
        col = 0
        while col < count:
            start = col
            while col < count and code.isDark(row, col):
                col += 1
            if col > start:
                path.rect(left + start * side, QR_BOTTOM + (count - 1 - row) * side, (col - start) * side, side)
            col += 1
    canvas.drawPath(path, stroke=0, fill=1)


def _draw_ticket(canvas, ticket, event, place, organizer, edited_at):
    y = HEIGHT - MARGIN - 4

    def write(text, font=REGULAR, size=9, max_lines=1, gap=0):
        nonlocal y
        for line in _wrap(text, font, size, max_lines):
            canvas.setFont(font, size)
            canvas.drawString(MARGIN, y, line)
            y -= size * 1.3
        y -= gap

    write("Connecte+", BOLD, 11, gap=8)
    write(printable(event.title) or "Événement", BOLD, 14, max_lines=3, gap=4)
    if event.status == Event.POSTPONED:
        write("Reporté", BOLD, 10)
    write(f"{_schedule(event)} (heure de Kinshasa)", BOLD, 9, max_lines=2)
    if event.status == Event.POSTPONED and event.previous_starts_at:
        write(f"Ancienne date : {_moment(event.previous_starts_at)}")
    y -= 4
    write(event.venue_name, max_lines=2)
    write(event.address, max_lines=3)
    write(place, gap=4)
    if organizer:
        write(f"Organisateur : {organizer}", max_lines=2)
    write(f"Type de billet : {ticket.ticket_type.name}", max_lines=2)

    _draw_qr(canvas, tokens.build_token(ticket.pk, event.pk))

    y = QR_BOTTOM - 9 * mm  # sous la marge blanche du QR
    write(ticket.code, BOLD, 11)
    write(f"Billet {ticket.sequence + 1} sur {ticket.order.quantity}", gap=3)
    for sentence in WARNINGS:
        write(sentence, size=8)
    write(f"Édité le {_moment(edited_at)}", size=7)


def build_tickets_pdf(tickets) -> bytes:
    """`tickets` : billets valides, avec `event`, `ticket_type` et `order` chargés (`services.valid_tickets_for_pdf`)."""
    events = {ticket.event_id: ticket.event for ticket in tickets}.values()
    cities = catalog_services.get_cities_by_ids([e.city_id for e in events])
    communes = catalog_services.get_communes_by_ids([e.commune_id for e in events if e.commune_id])
    organizers = identity_services.get_seller_summaries(
        [(e.organizer_context_type, e.organizer_context_id) for e in events])
    output, edited_at = io.BytesIO(), timezone.now()
    canvas = Canvas(output, pagesize=A5)
    canvas.setTitle(DOCUMENT_TITLE)
    canvas.setAuthor("Connecte+")
    with translation.override('fr'):
        for ticket in tickets:
            event = ticket.event
            place = [part.name for part in (communes.get(event.commune_id), cities.get(event.city_id)) if part]
            organizer = organizers.get((event.organizer_context_type, event.organizer_context_id))
            _draw_ticket(canvas, ticket, event, ', '.join(place), organizer and organizer.display_name, edited_at)
            canvas.showPage()
    canvas.save()
    return output.getvalue()
