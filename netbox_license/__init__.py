from netbox.plugins import PluginConfig
from django.urls import include, path
from .version import __version__
from .template_content import template_extensions

class NetboxLicenseConfig(PluginConfig):
    name = 'netbox_license'
    verbose_name = 'NetBox License'
    version = __version__
    description = 'License management Plugin for NetBox'
    base_url = 'license'
    author = 'Bart Van der Biest'
    author_email = 'bart@zimmo.be'
    min_version = '4.7.0'
    max_version = '4.7.99'
    default_settings = {
        'top_level_menu': True,
        # Days before expiry_date at which support_status becomes critical / warning
        'SUPPORT_STATUS_CRITICAL_DAYS': 30,
        'SUPPORT_STATUS_WARNING_DAYS': 90,
        # Background job that recalculates support_status (interval in minutes)
        'SUPPORT_STATUS_JOB_INTERVAL': 60,
        # Username used for change log entries & events created by the job (None = no change log/events)
        'SUPPORT_STATUS_JOB_USER': None,
    }

    def ready(self):
        super().ready()
        from . import events
        from . import signals
        from . import jobs

config = NetboxLicenseConfig