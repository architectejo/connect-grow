"""Fichier `.ics` d'un événement (RFC 5545) : « Ajouter à mon agenda » (Google Agenda, Outlook)."""
from datetime import timezone as dt_timezone

from django.utils import timezone


def _escape(text):
    text = (text or '').replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,')
    return text.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\\n')


def _stamp(value):
    return value.astimezone(dt_timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _fold(line):
    """Lignes de 75 octets au plus, sans couper un caractère UTF-8."""
    parts, current, size = [], '', 0
    for char in line:
        width = len(char.encode('utf-8'))
        if size + width > 75:
            parts.append(current)
            current, size = ' ', 1
        current += char
        size += width
    parts.append(current)
    return '\r\n'.join(parts)


def build_calendar(event, *, location) -> str:
    cancelled = event.status == event.CANCELLED
    lines = [
        'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//Connecte+//Evenements//FR', 'CALSCALE:GREGORIAN',
        'METHOD:PUBLISH', 'BEGIN:VEVENT', f'UID:{event.id}@connecteplus', f'DTSTAMP:{_stamp(timezone.now())}',
        f'DTSTART:{_stamp(event.starts_at)}', f'DTEND:{_stamp(event.ends_at)}',
        f'SEQUENCE:{event.calendar_sequence}', f"STATUS:{'CANCELLED' if cancelled else 'CONFIRMED'}",
        f'SUMMARY:{_escape(event.title)}', f'DESCRIPTION:{_escape(event.description)}',
        f'LOCATION:{_escape(location)}', 'END:VEVENT', 'END:VCALENDAR',
    ]
    return '\r\n'.join(_fold(line) for line in lines) + '\r\n'
