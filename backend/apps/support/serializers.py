from rest_framework import serializers

from .models import SupportTicket


class TicketCreateInput(serializers.Serializer):
    subject = serializers.CharField(max_length=150)
    category = serializers.ChoiceField(choices=[c for c, _ in SupportTicket.CATEGORY_CHOICES])
    body = serializers.CharField(allow_blank=False, trim_whitespace=True)
    context = serializers.CharField(max_length=255, required=False, allow_blank=True, default='')
    error_reference = serializers.CharField(max_length=64, required=False, allow_blank=True, default='')
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True, default='')


class MessageInput(serializers.Serializer):
    body = serializers.CharField(allow_blank=False, trim_whitespace=True)


class StatusInput(serializers.Serializer):
    status = serializers.ChoiceField(choices=[c for c, _ in SupportTicket.STATUS_CHOICES])


def category_body(c):
    return {'slug': c.slug, 'name': c.name, 'article_count': getattr(c, 'article_count', 0)}


def article_summary(a):
    return {'slug': a.slug, 'title': a.title, 'summary': a.summary, 'is_faq': a.is_faq,
            'category': {'slug': a.category.slug, 'name': a.category.name}}


def article_body(a):
    return {**article_summary(a), 'body': a.body, 'updated_at': a.updated_at}


def ticket_summary(t):
    return {'id': str(t.pk), 'reference': t.reference, 'subject': t.subject, 'category': t.category,
            'status': t.status, 'last_activity_at': t.last_activity_at, 'created_at': t.created_at}


def message_body(m):
    return {'id': str(m.pk), 'from_staff': m.is_staff, 'body': m.body, 'created_at': m.created_at}


def ticket_detail(t, messages):
    return {**ticket_summary(t), 'context': t.context, 'error_reference': t.error_reference,
            'messages': [message_body(m) for m in messages]}
