from django.apps import AppConfig


class CommonConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.common'
    label = 'common'

    def ready(self):
        from . import checks, sqlite_pragmas  # noqa: F401  (contrôles ; PRAGMA secure_delete des connexions SQLite)
