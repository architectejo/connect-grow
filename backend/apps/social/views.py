"""Vues de `/api/v1/social/` : fines (contrat : docs/specs/L2-10-contrat-api.md). Autorisation d'après l'organisation du chemin."""
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.pagination import StandardPagination

from . import services
from .serializers import ConnectInput, OptionsInput, connection_body, post_body


class _OrgView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    acting_context_exempt = "autorisé d'après le rôle réel dans l'organisation du chemin"

    def respond(self, data, code=status.HTTP_200_OK):
        response = Response(data, status=code)
        response['Cache-Control'] = 'private, no-store'
        return response


class ConnectionView(_OrgView):
    http_method_names = ['get', 'put', 'patch', 'delete', 'head', 'options']

    def get(self, request, org_id):
        return self.respond(connection_body(services.get_connection(request.user, org_id)))

    def put(self, request, org_id):
        body = ConnectInput(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        options = {k: data[k] for k in services.OPTION_FIELDS if k in data}
        connection = services.connect(request.user, org_id, page_id=data['page_id'], page_name=data['page_name'],
                                      token=data['access_token'], options=options)
        return self.respond(connection_body(connection))

    def patch(self, request, org_id):
        body = OptionsInput(data=request.data)
        body.is_valid(raise_exception=True)
        return self.respond(connection_body(services.update_options(request.user, org_id, dict(body.validated_data))))

    def delete(self, request, org_id):
        services.disconnect(request.user, org_id)
        return self.respond(None, status.HTTP_204_NO_CONTENT)


class PostListView(_OrgView):
    def get(self, request, org_id):
        queryset = services.posts_of(request.user, org_id, request.query_params.get('status'))
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response([post_body(p) for p in page])


class PostRetryView(_OrgView):
    http_method_names = ['post', 'options']

    def post(self, request, org_id, post_id):
        return self.respond(post_body(services.retry_post(request.user, org_id, post_id)))
