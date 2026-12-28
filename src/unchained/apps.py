from django.apps import AppConfig


class UnchainedConfig(AppConfig):
    name = "unchained"
    verbose_name = "Unchained"

    def ready(self):
        from . import checks  # noqa: F401
