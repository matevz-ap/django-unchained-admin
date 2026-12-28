"""
Change list filters with a form, for ``list_filter = [("field", SomeFilter)]``. They work with
any ModelAdmin; only an ``AutocompleteFilter`` with a class of its own, or for a reverse relation,
needs unchained's.

The ``Simple`` ones are like Django's ``SimpleListFilter``: for ``list_filter = [SomeFilter]``, with
a ``parameter_name`` and ``queryset()`` of your own. ``SimpleAutocompleteFilter`` needs unchained's
ModelAdmin.
"""

import datetime

from django import forms
from django.contrib import admin
from django.contrib.admin.options import IncorrectLookupParameters
from django.contrib.admin.utils import get_fields_from_path
from django.core import checks
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured, ValidationError
from django.db import models
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from . import conf
from .autocomplete import (
    COMBOBOX_MEDIA,
    FILTER_SCOPE,
    PARAMETER_SCOPE,
    Autocomplete,
    AutocompleteViewMixin,
    Combobox,
    ComboboxMultiple,
    ModelAutocomplete,
)
from .panels import can_view

__all__ = [
    "AutocompleteFilter",
    "FormFilter",
    "MultipleChoiceFilter",
    "RangeFilter",
    "SimpleAutocompleteFilter",
    "SimpleFormFilter",
    "SimpleMultipleChoiceFilter",
    "SimpleTextFilter",
    "TextFilter",
]


def _drop_empty(params, name):
    """Inputs left empty are part of the query string, but they don't filter."""
    if name in params:
        if values := [v for v in params[name] if v.strip()]:
            params[name] = values
        else:
            del params[name]


def _summarize(labels):
    return f"{labels[0]} +{len(labels) - 1}" if len(labels) > 1 else "".join(labels)


class FormMixin:
    """The form in a filter's menu. ``parameters`` are the names of its inputs."""

    template = "unchained/form_filter.html"
    form_template = None
    # Whether the form has a button. Without one, a script has to submit it.
    submit_button = True

    def get_values(self, name):
        return self.used_parameters.get(name, [])

    def get_value(self, name):
        return values[-1] if (values := self.get_values(name)) else ""

    def get_summary(self):
        """What is being filtered by, shown on the closed filter."""
        return ""

    def get_form_context(self):
        return {}

    def render_form(self):
        return render_to_string(self.form_template, {"filter": self, **self.get_form_context()})

    def hidden_parameters(self):
        """The rest of the query string, so submitting the form keeps it."""
        for name, values in self.changelist.filter_params.items():
            if name not in self.parameters:
                for value in values:
                    yield name, value

    def choices(self, changelist):
        """Links below the form."""
        self.changelist = changelist
        if any(self.get_values(name) for name in self.parameters):
            yield {
                "selected": False,
                "query_string": changelist.get_query_string(remove=self.parameters),
                "display": _("All"),
            }


class FormFilter(FormMixin, admin.FieldListFilter):
    """
    Base class. ``get_parameters()`` names the query string parameters, which are ordinary
    field lookups, and ``render_form()`` returns the inputs for them.
    """

    def __init__(self, field, request, params, model, model_admin, field_path):
        self.field = field
        self.field_path = field_path
        self.model_admin = model_admin
        self.parameters = self.get_parameters()
        for name in self.parameters:
            _drop_empty(params, name)
        super().__init__(field, request, params, model, model_admin, field_path)

    def get_parameters(self):
        raise NotImplementedError

    def expected_parameters(self):
        return self.parameters


class SimpleFormFilter(FormMixin, admin.SimpleListFilter):
    """
    Base class for a parameter that isn't a field lookup. Define ``title``, ``parameter_name`` and
    ``queryset()``, where ``value()`` is the text that was entered, or None.
    """

    # Whether value() is a list, which is empty without any values.
    multiple = False

    def __init__(self, request, params, model, model_admin):
        self.model_admin = model_admin
        self.lookup = self.parameter_name
        self.parameters = [self.parameter_name]
        _drop_empty(params, self.parameter_name)
        values = params.get(self.parameter_name)
        super().__init__(request, params, model, model_admin)
        if values:
            self.used_parameters[self.parameter_name] = values  # Django only keeps the last one

    def lookups(self, request, model_admin):
        return ()

    def has_output(self):
        return True

    def get_values(self, name):
        value = self.used_parameters.get(name)
        if value is None:
            return []
        return value if isinstance(value, list) else [value]  # Django sets one to count facets

    def value(self):
        values = self.get_values(self.parameter_name)
        return values if self.multiple else self.get_value(self.parameter_name) or None


class EmptyLinkMixin:
    """A link to the rows without a value, for fields that can be empty."""

    restricted = False

    def has_output(self):
        # Django discards a filter AND its query when has_output() is false.
        # Keep active restrictions (including saved views), with just a clear link.
        return bool(self.used_parameters) or not self.restricted

    @property
    def lookup(self):
        """The same parameter as Django's filters, so existing links keep working."""
        if self.field.is_relation:
            return f"{self.field_path}__{self.field.target_field.name}__exact"
        return f"{self.field_path}__exact"

    @property
    def isnull(self):
        return f"{self.field_path}__isnull"

    def get_parameters(self):
        return [self.lookup, self.isnull]

    def get_summary(self):
        if self.restricted:
            return _("Filtered")
        if self.get_value(self.isnull):
            return self.empty_label
        return _summarize(self.get_selected_labels())

    @property
    def empty_label(self):
        return _("No %s") % self.title

    def choices(self, changelist):
        yield from super().choices(changelist)
        if not self.restricted and (self.field.null or self.field.many_to_many):
            yield {
                "selected": bool(self.get_value(self.isnull)),
                "query_string": changelist.get_query_string(
                    {self.isnull: "True"}, remove=[self.lookup]
                ),
                "display": self.empty_label,
            }


class ComboboxFormMixin:
    """A search box for ``lookup``, with the suggestions of ``source``."""

    # An Autocomplete class of your own.
    autocomplete = None
    # Match any of several values.
    multiple = False
    submit_button = False

    @property
    def media(self):
        return forms.Media() if self.restricted else COMBOBOX_MEDIA

    def get_selected_labels(self):
        values = self.get_values(self.lookup)
        return list(self.source.get_labels(values).values()) if values else []

    def get_url(self):
        """Where the suggestions come from. None is Django's own view."""

    def render_form(self):
        widget = (ComboboxMultiple if self.multiple else Combobox)(self.source, self.get_url())
        widget.combobox_attrs = {
            "data-inline": True,
            "data-label": str(self.title),
            "data-placeholder": _("Search"),
        }
        values = self.get_values(self.lookup)
        if not self.multiple:
            values = values[-1:]
        return widget.render(self.lookup, values, {"id": f"filter-{self.lookup}"})


class AutocompleteFilter(ComboboxFormMixin, EmptyLinkMixin, FormFilter):
    """
    Searches instead of listing every related object, which are not even loaded. Without
    ``autocomplete``, the related model's admin needs ``search_fields``. The field may also be a
    reverse relation: the name of a foreign key's or many-to-many field's other side. With an
    ``autocomplete``, it doesn't have to be a relation.
    """

    def __init__(self, field, request, params, model, model_admin, field_path):
        self.source = (self.autocomplete or ModelAutocomplete)(model_admin, field)
        self.source.request = request
        self.restricted = not self.source.has_permission(request)
        super().__init__(field, request, params, model, model_admin, field_path)
        if isinstance(field, models.ForeignObjectRel):
            self.title = field.related_model._meta.verbose_name  # like Django's own filter

    def get_url(self):
        if not self.autocomplete and not isinstance(self.field, models.ForeignObjectRel):
            return None
        opts = self.model_admin.opts
        return reverse(
            f"admin:{opts.app_label}_{opts.model_name}_autocomplete",
            args=(f"{FILTER_SCOPE}.{self.field_path}",),
            current_app=self.model_admin.admin_site.name,
        )


class SimpleAutocompleteFilter(ComboboxFormMixin, SimpleFormFilter):
    """
    Searches the objects of ``model``, whose admin needs ``search_fields`` unless there is an
    ``autocomplete``. ``value()`` is a primary key as text, or a list with ``multiple``.
    """

    model = None

    def __init__(self, request, params, model, model_admin):
        self.source = self.get_source(model_admin)
        self.source.request = request
        self.restricted = not self.source.has_permission(request)
        super().__init__(request, params, model, model_admin)
        if self.model:
            for value in self.get_values(self.parameter_name):
                try:
                    self.source.field.to_python(value)
                except ValidationError as error:
                    raise IncorrectLookupParameters(error) from error

    @classmethod
    def get_source(cls, model_admin):
        """The Autocomplete, for a field that no model has."""
        if cls.model:
            field = models.ForeignKey(cls.model, models.DO_NOTHING)
        elif cls.autocomplete:
            field = models.CharField()
        else:
            raise ImproperlyConfigured(
                f"The list filter '{cls.__name__}' must define 'model' or 'autocomplete'."
            )
        field.set_attributes_from_name(cls.parameter_name)
        return (cls.autocomplete or ModelAutocomplete)(model_admin, field)

    def has_output(self):
        # Without output, Django would discard an active filter's query too.
        return bool(self.used_parameters) or not self.restricted

    def get_summary(self):
        return _("Filtered") if self.restricted else _summarize(self.get_selected_labels())

    def get_url(self):
        return self.model_admin.get_autocomplete_url(f"{PARAMETER_SCOPE}.{self.parameter_name}")


class CheckboxesMixin:
    """Checkboxes for ``options``, a list of (value, label)."""

    form_template = "unchained/multiple_choice_filter.html"

    def get_selected_labels(self):
        values = self.get_values(self.lookup)
        return [str(label) for value, label in self.options if str(value) in values]

    def choices(self, changelist):
        self.counts = self.get_facet_queryset(changelist) if changelist.add_facets else {}
        yield from super().choices(changelist)

    def get_form_context(self):
        values = self.get_values(self.lookup)
        return {
            "options": [
                {
                    "value": str(value),  # not localized by the template
                    "label": label,
                    "checked": str(value) in values,
                    "count": self.counts.get(f"{i}__c"),
                }
                for i, (value, label) in enumerate(self.options)
            ]
        }


class MultipleChoiceFilter(CheckboxesMixin, EmptyLinkMixin, FormFilter):
    """Checkboxes: rows that match any of the checked choices. For choices and relations."""

    def __init__(self, field, request, params, model, model_admin, field_path):
        if field.flatchoices:
            self.options = [(v, label) for v, label in field.flatchoices if v not in (None, "")]
        elif field.is_relation:
            site, related = model_admin.admin_site, field.remote_field.model
            self.restricted = not can_view(site, request, related)
            if self.restricted:
                self.options = []
            elif related_admin := site._registry.get(related):
                queryset = related_admin.get_queryset(request)
                self.options = [
                    (getattr(obj, field.target_field.attname), str(obj))
                    for obj in queryset.complex_filter(field.get_limit_choices_to())
                    if related_admin.has_view_permission(request, obj)
                ]
            else:
                self.options = field.get_choices(include_blank=False)
        else:
            raise ImproperlyConfigured(
                f"The list filter '{type(self).__name__}' cannot be used with field "
                f"'{field.name}', which has no choices and is not a relation."
            )
        super().__init__(field, request, params, model, model_admin, field_path)

    def has_output(self):
        return bool(self.used_parameters) or len(self.options) > 1

    def get_facet_counts(self, pk_attname, filtered_qs):
        return {
            f"{i}__c": models.Count(pk_attname, filter=models.Q(**{self.lookup: value}))
            for i, (value, _label) in enumerate(self.options)
        }


class SimpleMultipleChoiceFilter(CheckboxesMixin, SimpleFormFilter):
    """Checkboxes for the choices of ``lookups()``. ``value()`` is a list of the checked ones."""

    multiple = True

    def __init__(self, request, params, model, model_admin):
        super().__init__(request, params, model, model_admin)
        # Counting facets passes these to queryset(), as the same text as in the query string.
        self.lookup_choices = [(str(value), label) for value, label in self.lookup_choices]

    @property
    def options(self):
        return self.lookup_choices

    def has_output(self):
        return bool(self.used_parameters) or bool(self.options)

    def get_summary(self):
        return _summarize(self.get_selected_labels())


class RangeFilter(FormFilter):
    """From and to, both inclusive. For dates, dates with times, and numbers."""

    form_template = "unchained/range_filter.html"

    def __init__(self, field, request, params, model, model_admin, field_path):
        self.is_date = isinstance(field, models.DateField)  # DateTimeField is one, too
        numbers = (models.IntegerField, models.FloatField, models.DecimalField, models.AutoField)
        if not self.is_date and not isinstance(field, numbers):
            raise ImproperlyConfigured(
                f"The list filter '{type(self).__name__}' cannot be used with field "
                f"'{field.name}', which is neither a date nor a number."
            )
        super().__init__(field, request, params, model, model_admin, field_path)

    def get_parameters(self):
        return [f"{self.field_path}__gte", f"{self.field_path}__lte"]

    def parse(self, name):
        if not (value := self.get_value(name)):
            return None
        try:
            if self.is_date:
                return datetime.date.fromisoformat(value)
            return self.field.to_python(value)
        except (ValueError, ValidationError) as error:
            raise IncorrectLookupParameters(error) from error

    def queryset(self, request, queryset):
        start, end = map(self.parse, self.parameters)
        lookups = dict(zip(self.parameters, (start, end), strict=True))
        if isinstance(self.field, models.DateTimeField):
            # Whole days in the current time zone, up to the start of the day after.
            lookups = {self.parameters[0]: self._midnight(start)}
            if end:
                try:
                    end += datetime.timedelta(days=1)
                except OverflowError as error:
                    raise IncorrectLookupParameters(error) from error
                lookups[f"{self.field_path}__lt"] = self._midnight(end)
        return queryset.filter(**{k: v for k, v in lookups.items() if v is not None})

    def _midnight(self, day):
        if day is None:
            return None
        moment = datetime.datetime.combine(day, datetime.time.min)
        return timezone.make_aware(moment) if timezone.is_aware(timezone.now()) else moment

    def get_summary(self):
        start, end = (
            formats.localize(value) if (value := self.parse(name)) is not None else ""
            for name in self.parameters
        )
        if start and end:
            return start if start == end else f"{start} – {end}"
        return f"≥ {start}" if start else f"≤ {end}" if end else ""

    def get_form_context(self):
        labels = (_("From"), _("To"))
        return {
            "type": "date" if self.is_date else "number",
            "inputs": [
                {"name": name, "value": self.get_value(name), "label": label}
                for name, label in zip(self.parameters, labels, strict=True)
            ],
        }


class TextMixin:
    form_template = "unchained/text_filter.html"

    def get_summary(self):
        return self.get_value(self.parameters[0])

    def get_form_context(self):
        return {"name": self.parameters[0], "value": self.get_value(self.parameters[0])}


class TextFilter(TextMixin, FormFilter):
    """Rows whose field contains a text."""

    lookup_type = "icontains"

    def get_parameters(self):
        return [f"{self.field_path}__{self.lookup_type}"]


class SimpleTextFilter(TextMixin, SimpleFormFilter):
    """A text input."""


def get_media(cl):
    """Files the change list's filters need."""
    return sum((getattr(spec, "media", forms.Media()) for spec in cl.filter_specs), forms.Media())


def split_filters(cl, shown=()):
    """
    The filters in the toolbar, and those in the panel: all of them, if there are more than fit
    the toolbar. One that is in use is always in the toolbar, so the list is never narrowed by
    something out of sight. ``shown`` are parameters that the page shows elsewhere.
    Phones have all of them in the panel, and only their number in the toolbar.
    """
    specs = cl.filter_specs
    limit = getattr(cl.model_admin, "list_filter_visible", conf.get("LIST_FILTER_VISIBLE"))
    if limit is None or len(specs) <= limit:
        return specs, []
    used = filters_in_use(cl, shown)
    return [spec for i, spec in enumerate(specs) if i < limit or spec in used], specs


def filters_in_use(cl, shown=()):
    """The filters that narrow the list, other than by the parameters in ``shown``."""

    def in_use(spec):
        names = set(spec.expected_parameters()).difference(shown)
        return any(any(cl.filter_params.get(name, ())) for name in names)

    return [spec for spec in cl.filter_specs if in_use(spec)]


def check_filters(model_admin):
    errors = []
    if not isinstance(model_admin.list_filter, (list, tuple)):
        return errors  # reported by Django
    for item in model_admin.list_filter:
        if isinstance(item, type) and issubclass(item, SimpleAutocompleteFilter):
            errors += _check_simple_autocomplete(model_admin, item)
            continue
        if not (isinstance(item, (list, tuple)) and len(item) == 2):
            continue
        path, cls = item
        if not (isinstance(cls, type) and issubclass(cls, AutocompleteFilter)):
            continue
        source = cls.autocomplete or ModelAutocomplete
        message = None
        try:
            field = get_fields_from_path(model_admin.model, path)[-1]
        except (FieldDoesNotExist, AttributeError):
            message = f"refers to '{path}', which is not a field."
        else:
            if not (isinstance(source, type) and issubclass(source, Autocomplete)):
                message = f"has autocomplete {source!r}, which is not an Autocomplete class."
            elif (
                cls.autocomplete or isinstance(field, models.ForeignObjectRel)
            ) and not isinstance(model_admin, AutocompleteViewMixin):
                message = "needs 'unchained.admin.ModelAdmin' for its autocomplete."
            else:
                errors += source(model_admin, field).check()
        if message:
            errors.append(_check_error(model_admin, cls, message))
    return errors


def _check_simple_autocomplete(model_admin, cls):
    source = cls.autocomplete or ModelAutocomplete
    if not cls.parameter_name:
        message = "must define 'parameter_name'."
    elif not cls.model and not cls.autocomplete:
        message = "must define 'model' or 'autocomplete'."
    elif not (isinstance(source, type) and issubclass(source, Autocomplete)):
        message = f"has autocomplete {source!r}, which is not an Autocomplete class."
    elif not isinstance(model_admin, AutocompleteViewMixin):
        message = "needs 'unchained.admin.ModelAdmin' for its autocomplete."
    else:
        return cls.get_source(model_admin).check()
    return [_check_error(model_admin, cls, message)]


def _check_error(model_admin, cls, message):
    return checks.Error(
        f"The filter '{cls.__name__}' {message}", obj=type(model_admin), id="unchained.E005"
    )
