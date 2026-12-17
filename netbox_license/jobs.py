import uuid

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from core.exceptions import JobFailed
from netbox.jobs import JobRunner, system_job
from utilities.request import NetBoxFakeRequest, apply_request_processors

from netbox_license.models.license import License


def _plugin_setting(name, default=None):
    return getattr(settings, 'PLUGINS_CONFIG', {}).get('netbox_license', {}).get(name, default)


def _build_fake_request(user):
    """
    NetBox only records change log entries and enqueues events when a request is active.
    A system job has no request, so we create a fake one tied to the configured user,
    the same way NetBox does for scripts and other background jobs.
    """
    return NetBoxFakeRequest({
        'id': uuid.uuid4(),
        'user': user,
        'META': {},
        'COOKIES': {},
        'POST': {},
        'GET': {},
        'FILES': {},
        'method': 'POST',
        'path': '',
        'path_info': '',
    })


@system_job(interval=_plugin_setting('SUPPORT_STATUS_JOB_INTERVAL', 60))
class LicenseSupportStatusJob(JobRunner):
    """
    Recalculate the support_status of every license based on its expiry_date.
    Thresholds come from SUPPORT_STATUS_CRITICAL_DAYS / SUPPORT_STATUS_WARNING_DAYS.
    """

    class Meta:
        name = "License Support Status Check"

    def run(self, *args, **kwargs):
        username = _plugin_setting('SUPPORT_STATUS_JOB_USER')

        if not username:
            self.logger.warning(
                "SUPPORT_STATUS_JOB_USER is not set: support statuses will be updated, "
                "but no change log entries or events will be generated."
            )
            self.update_statuses()
            return

        try:
            user = get_user_model().objects.get(username=username, is_active=True)
        except get_user_model().DoesNotExist:
            self.logger.error(f"SUPPORT_STATUS_JOB_USER '{username}' does not exist or is not active.")
            raise JobFailed()

        # Activate change logging & event tracking (events are flushed when this block exits)
        with apply_request_processors(_build_fake_request(user)):
            self.update_statuses()

    def update_statuses(self):
        updated = 0

        with transaction.atomic():
            for license in License.objects.all():
                new_status = license.compute_support_status()
                if license.support_status == new_status:
                    continue

                old_status = license.support_status
                license.snapshot()  # pre-change data for the change log
                license.support_status = new_status
                license.save()
                updated += 1
                self.logger.info(f"License {license} (pk={license.pk}): {old_status} -> {new_status}")

        self.logger.info(f"Support status check completed: {updated} license(s) updated.")
