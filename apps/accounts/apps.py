from django.apps import AppConfig
from django.db.models.signals import post_migrate


class AccountsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.accounts'

    def ready(self):
        from .administrators import sync_administrator_group

        # Runs after the social app's permissions exist (#57), so the group
        # can hold them.
        post_migrate.connect(
            sync_administrator_group, sender=self.apps.get_app_config('social'),
            dispatch_uid='sync_administrator_group',
        )
