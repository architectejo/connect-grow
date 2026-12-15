"""Vues de `/api/v1/support/` : fines (contrat : docs/specs/L1-21-contrat-api.md)."""
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.pagination import StandardPagination
from apps.common.throttles import PublicIpThrottle
from apps.moderation.services import record_audit

from . import services
from .serializers import (MessageInput, StatusInput, TicketCreateInput, article_body, article_summary, category_body,
                          message_body, ticket_detail, ticket_summary)

GUEST_TOKEN_HEADER = 'HTTP_X_SUPPORT_TOKEN'


class TicketCreateThrottle(PublicIpThrottle):
    """Ouverture de demandes : par adresse IP (visiteur ou connecté)."""
    scope = 'support_ticket'
    rate = '10/hour'


class MessageThrottle(PublicIpThrottle):
    scope = 'support_message'
    rate = '60/hour'


class GuestReadThrottle(PublicIpThrottle):
    """Essais de jeton visiteur : limités par IP (anti-devinette)."""
    scope = 'support_guest'
    rate = '120/hour'


class _Base(APIView):
    acting_context_exempt = "demande rattachée au compte réel, hors contexte vendeur"

    def respond(self, data, code=status.HTTP_200_OK):
        response = Response(data, status=code)
        response['Cache-Control'] = 'private, no-store'
        return response

    def paginate(self, queryset, request, serializer):
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response([serializer(o) for o in page])


class _Public(_Base):
    permission_classes = [permissions.AllowAny]


class ConfigView(_Public):
    def get(self, request):
        return Response(services.config())


class HelpCategoryListView(_Public):
    def get(self, request):
        return Response([category_body(c) for c in services.help_categories()])


class HelpArticleListView(_Public):
    def get(self, request):
        params = request.query_params
        queryset = services.help_articles(params.get('category'), params.get('q'), params.get('faq') in ('1', 'true'))
        return self.paginate(queryset, request, article_summary)


class HelpArticleDetailView(_Public):
    def get(self, request, slug):
        return Response(article_body(services.get_article(slug)))


class TicketCreateView(_Public):
    """Ouvrir une demande (connecté, ou visiteur avec e-mail)."""
    http_method_names = ['post', 'options']

    def get_throttles(self):
        return super().get_throttles() + [TicketCreateThrottle()]

    def post(self, request):
        body = TicketCreateInput(data=request.data)
        body.is_valid(raise_exception=True)
        ticket, token = services.create_ticket(request.user, **body.validated_data)
        data = ticket_detail(ticket, ticket.messages.all())
        if token:
            data['access_token'] = token  # visiteur : montré une seule fois, nécessaire pour suivre la demande
        return self.respond(data, status.HTTP_201_CREATED)


class TicketListView(_Base):
    """Mes demandes (connecté)."""
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return self.paginate(services.tickets_of(request.user), request, ticket_summary)


class TicketDetailView(_Base):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, ticket_id):
        ticket = services.get_own_ticket(request.user, ticket_id)
        return self.respond(ticket_detail(ticket, services.messages_of(ticket)))


class TicketMessageView(_Base):
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['post', 'options']

    def get_throttles(self):
        return super().get_throttles() + [MessageThrottle()]

    def post(self, request, ticket_id):
        body = MessageInput(data=request.data)
        body.is_valid(raise_exception=True)
        return self.respond(message_body(services.post_message(request.user, ticket_id, body.validated_data['body'])),
                            status.HTTP_201_CREATED)


class TicketCloseView(_Base):
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['post', 'options']

    def post(self, request, ticket_id):
        return self.respond(ticket_summary(services.close_ticket(request.user, ticket_id)))


class GuestTicketView(_Public):
    def get_throttles(self):
        return super().get_throttles() + [GuestReadThrottle()]

    def get(self, request, ticket_id):
        ticket = services.get_guest_ticket(ticket_id, request.META.get(GUEST_TOKEN_HEADER, ''))
        return self.respond(ticket_detail(ticket, services.messages_of(ticket)))


class GuestMessageView(_Public):
    http_method_names = ['post', 'options']

    def get_throttles(self):
        return super().get_throttles() + [GuestReadThrottle(), MessageThrottle()]

    def post(self, request, ticket_id):
        body = MessageInput(data=request.data)
        body.is_valid(raise_exception=True)
        message = services.post_guest_message(ticket_id, request.META.get(GUEST_TOKEN_HEADER, ''), body.validated_data['body'])
        return self.respond(message_body(message), status.HTTP_201_CREATED)


# --- Personnel : droits Django du groupe « Support », contrôlés dans les services -----------------

class StaffTicketListView(_Base):
    def get(self, request):
        params = request.query_params
        queryset = services.staff_tickets(request.user, params.get('status'), params.get('category'), params.get('q'))
        return self.paginate(queryset, request, ticket_summary)


class StaffTicketDetailView(_Base):
    def get(self, request, ticket_id):
        ticket = services.staff_ticket(request.user, ticket_id)
        data = ticket_detail(ticket, services.messages_of(ticket))
        data['requester'] = 'guest' if ticket.user_id is None else 'member'
        if ticket.user_id is None:
            data['guest_email'] = ticket.guest_email
        # Lecture d'une demande par le personnel journalisée (règle 12) ; l'e-mail du visiteur n'est jamais recopié.
        record_audit(
            request.user, 'SUPPORT_TICKET_READ', target=ticket,
            details=f"ticket={ticket.pk}; requester={data['requester']}; guest_email_shown={str(ticket.user_id is None).lower()}",
        )
        return self.respond(data)


class StaffReplyView(_Base):
    http_method_names = ['post', 'options']

    def post(self, request, ticket_id):
        body = MessageInput(data=request.data)
        body.is_valid(raise_exception=True)
        return self.respond(message_body(services.staff_reply(request.user, ticket_id, body.validated_data['body'])),
                            status.HTTP_201_CREATED)


class StaffStatusView(_Base):
    http_method_names = ['post', 'options']

    def post(self, request, ticket_id):
        body = StatusInput(data=request.data)
        body.is_valid(raise_exception=True)
        return self.respond(ticket_summary(services.staff_set_status(request.user, ticket_id, body.validated_data['status'])))
