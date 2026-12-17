import re
import calendar
from datetime import timedelta

import django_filters
from django.utils import timezone
from django.utils.translation import gettext as _
from django.db.models import Q
from django.db import models
from netbox_license.models.license import License
from netbox_license.models.licensetype import LicenseType
from netbox_license.choices import VolumeTypeChoices, LicenseModelChoices, LicenseSupportStatusChoices, LicenseStatusChoices, LicenseAssignmentChoices, ExpiresInUnitChoices
from netbox.filtersets import NetBoxModelFilterSet
from utilities.filters import MultiValueCharFilter
from dcim.models import Manufacturer, Device
from virtualization.models import VirtualMachine, Cluster

class LicenseFilterSet(NetBoxModelFilterSet):
    license_type__manufacturer_id = django_filters.ModelMultipleChoiceFilter(
        field_name='license_type__manufacturer',
        queryset=Manufacturer.objects.all(),
        label=_('License Type Manufacturer (ID)'),
    )

    license_type__manufacturer = django_filters.ModelMultipleChoiceFilter(
        field_name='license_type__manufacturer__slug',
        queryset=Manufacturer.objects.all(),
        to_field_name='slug',
        label=_('License Type Manufacturer (slug)'),
    )


    license_model = django_filters.MultipleChoiceFilter(
        field_name='license_type__license_model',
        choices=LicenseModelChoices,
        label='License Model'
    )
    license_type_id = django_filters.ModelMultipleChoiceFilter(
        field_name='license_type',
        queryset=LicenseType.objects.all(),
        label="License Type (ID)"
    )
    volume_type = django_filters.MultipleChoiceFilter(
        field_name='license_type__volume_type',
        choices=VolumeTypeChoices,
        label="Volume Type"
    )

    license_key = django_filters.CharFilter(
        lookup_expr='icontains',
        label="License Key"
    )

    serial_number = MultiValueCharFilter(
        method='filter_serial_number',
        label="Serial Number"
    )

    status = django_filters.MultipleChoiceFilter(
        choices=LicenseStatusChoices,
        label="Status"
    )

    support_status = django_filters.MultipleChoiceFilter(
        choices=LicenseSupportStatusChoices,
        label="Support Status"
    )


    parent_license = django_filters.ModelChoiceFilter(
        queryset=License.objects.filter(parent_license__isnull=True),
        label="Parent License"
    )
    parent_license_type = django_filters.ModelMultipleChoiceFilter(
        field_name='parent_license__license_type',
        queryset=LicenseType.objects.all(),
        label="Parent License Type"
    )

    child_license = django_filters.ModelMultipleChoiceFilter(
        field_name='sub_licenses',
        queryset=License.objects.exclude(parent_license__isnull=True),
        label="Child Licenses"
    )

    is_parent_license = django_filters.BooleanFilter(
        method='filter_is_parent_license',
        label='Is Parent License'
    )

    is_child_license = django_filters.BooleanFilter(
        field_name='parent_license',
        lookup_expr='isnull',
        exclude=True,
        label='Is Child License'
    )

    is_assigned = django_filters.MultipleChoiceFilter(
        method='filter_is_assigned',
        label='Is Assigned',
        choices=LicenseAssignmentChoices,
    )

    assignments__device_id = django_filters.ModelMultipleChoiceFilter(
        field_name='assignments__device',
        queryset=Device.objects.all(),
        label='Assigned to Device (ID)',
    )

    assignments__virtual_machine_id = django_filters.ModelMultipleChoiceFilter(
        field_name='assignments__virtual_machine',
        queryset=VirtualMachine.objects.all(),
        label='Assigned to VM (ID)',
    )

    assignments__virtual_machine__cluster_id = django_filters.ModelMultipleChoiceFilter(
        field_name='assignments__virtual_machine__cluster',
        queryset=Cluster.objects.all(),
        label='Assigned to Cluster (ID)',
    )

    purchase_date = django_filters.DateFromToRangeFilter(label="Purchase Date (Between)")
    expiry_date = django_filters.DateFromToRangeFilter(label="Expiry Date (Between)")

    # "Expires in <number> <unit>": licenses expiring between today and today + period.
    # The unit is read inside filter_expires_in, so its own filter does nothing.
    expires_in = django_filters.NumberFilter(
        method='filter_expires_in',
        label='Expires in'
    )
    expires_in_unit = django_filters.ChoiceFilter(
        method='filter_noop',
        choices=ExpiresInUnitChoices,
        label='Expires in (unit)'
    )

    base_license_type_id = django_filters.NumberFilter(method='filter_by_base_license_type')

    class Meta:
        model = License
        fields = [
            "license_key", "serial_number","license_type__manufacturer", "license_type_id", "status", "support_status",
            "volume_type", "license_model", "parent_license", "parent_license_type",
            "child_license", "is_parent_license", "is_child_license",
            "purchase_date", "expiry_date", "is_assigned",
        ]


    def filter_is_parent_license(self, queryset, name, value):
        if value:
            return queryset.filter(sub_licenses__isnull=False).distinct()
        return queryset.filter(sub_licenses__isnull=True)
    
    ### Filter licenses based on assignments: fully assigned, partly assigned, or not assigned.
    def filter_is_assigned(self, queryset, name, value):
        queryset = queryset.annotate(
            assigned_volume=models.Sum('assignments__volume')
        )
        q = models.Q()
        if 'fully' in value:
            q |= models.Q(assigned_volume=models.F('volume_limit'), assigned_volume__isnull=False)
        if 'partly' in value:
            q |= models.Q(assigned_volume__gt=0, assigned_volume__lt=models.F('volume_limit'))
            q |= models.Q(assigned_volume__gt=0, volume_limit__isnull=True)
        if 'not' in value:
            q |= models.Q(assigned_volume__isnull=True) | models.Q(assigned_volume=0)
        return queryset.filter(q).distinct().order_by('id')


    ### Filter licenses that expire within <expires_in> <expires_in_unit> from today (already expired ones excluded).
    def filter_expires_in(self, queryset, name, value):
        if value is None or value < 0:
            return queryset

        amount = int(value)
        unit = self.data.get('expires_in_unit') or ExpiresInUnitChoices.DAYS
        today = timezone.now().date()

        if unit == ExpiresInUnitChoices.WEEKS:
            end_date = today + timedelta(weeks=amount)
        elif unit == ExpiresInUnitChoices.MONTHS:
            end_date = self._add_months(today, amount)
        elif unit == ExpiresInUnitChoices.YEARS:
            end_date = self._add_months(today, amount * 12)
        else:
            end_date = today + timedelta(days=amount)

        return queryset.filter(expiry_date__gte=today, expiry_date__lte=end_date)

    @staticmethod
    def _add_months(start, months):
        # Clamp the day to the last day of the target month (e.g. 31 Jan + 1 month = 28/29 Feb)
        month_index = start.month - 1 + months
        year = start.year + month_index // 12
        month = month_index % 12 + 1
        day = min(start.day, calendar.monthrange(year, month)[1])
        return start.replace(year=year, month=month, day=day)

    def filter_noop(self, queryset, name, value):
        return queryset

    def filter_by_base_license_type(self, queryset, name, value):
        try:
            license_type = LicenseType.objects.get(pk=value)
            if license_type.license_model == "expansion" and license_type.base_license:
                return queryset.filter(license_type=license_type.base_license)
        except LicenseType.DoesNotExist:
            return queryset.none()
        return queryset.none()

    def filter_serial_number(self, queryset, name, value):
        # Accepts multiple values (?serial_number=A&serial_number=B) as well as
        # comma/whitespace-separated values in one field ("A, B"); matches any of them.
        terms = [t for v in value for t in re.split(r"[,;\s]+", v) if t]
        if not terms:
            return queryset
        query = Q()
        for term in terms:
            query |= Q(serial_number__icontains=term)
        return queryset.filter(query)

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(
            Q(license_key__icontains=value) |
            Q(serial_number__icontains=value) |
            Q(description__icontains=value) |
            Q(license_type__manufacturer__name__icontains=value)|
            Q(license_type__name__icontains=value) 
        ).distinct()