"""
Autocompletes: searchable selects for foreign keys, many-to-many and plain fields.

``autocomplete_fields`` keeps working through Django's own view, with a small script instead
of select2. ``ModelAdmin.autocompletes`` swaps in a class of your own per field.
"""

from itertools import islice

from django import forms
from django.contrib.admin.options import InlineModelAdmin, ModelAdmin
from django.contrib.admin.utils import get_fields_from_path
from django.contrib.admin.widgets import AutocompleteMixin as DjangoAutocompleteMixin
from django.contrib.admin.widgets import AutocompleteSelect, AutocompleteSelectMultiple
from django.core import checks
from django.core.exceptions import (
    EmptyResultSet,
    FieldDoesNotExist,
    PermissionDenied,
    ValidationError,
)
from django.db import models
from django.forms.models import ModelChoiceIterator
from django.forms.utils import flatatt
from django.http import Http404, JsonResponse
from django.urls import path, reverse
from django.utils.datastructures import MultiValueDict
from django.utils.html import format_html
from django.utils.http import urlencode
from django.utils.translation import gettext as _

from . import icons
from .panels import can_view

FILTER_SCOPE = "list_filter"
PARAMETER_SCOPE = "list_parameter"  # filters without a field


def fetch_once(queryset, cache):
    """The queryset's objects as a list, remembered in ``cache`` by their SQL."""
    try:
        key = (queryset.db, *queryset.query.get_compiler(queryset.db).as_sql())
        if key not in cache:
            cache[key] = list(queryset)
        return cache[key]
    except EmptyResultSet:  # .none()
        return []
    except TypeError:  # unhashable parameters
        return list(queryset)


class Autocomplete:
    """
    Suggestions from anywhere. Override ``search()``, and ``get_value_label()`` if the stored
    value isn't what people should read.
    """

    # Names of other fields in the form. Their values are passed to search(), and changing one
    # of them clears this field.
    depends_on = []
    # How many characters to type before searching.
    min_length = 0
    page_size = 20
    placeholder = ""

    def __init__(self, model_admin, field):
        self.model_admin = model_admin
        self.admin_site = model_admin.admin_site
        self.field = field
        self._cache = {}

    def has_permission(self, request):
        """Being allowed to view or add the form's own model is always required."""
        return True

    def search(self, request, term, values):
        """
        Return (value, label) pairs, or dicts that may also have a "description" and an "icon"
        (a name, or a name and a color). ``values`` has the values of the ``depends_on``
        fields: strings, or None for an empty field.
        """
        raise NotImplementedError("Autocomplete classes must define search().")

    def get_value_label(self, value):
        return value

    def get_labels(self, values):
        """{value: label} for values that are already selected."""
        return {value: str(self.get_value_label(value)) for value in values}

    def get_item(self, result):
        """One of search()'s results as a dict."""
        if isinstance(result, dict):
            return result
        value, label = result
        return {"value": value, "label": label}

    def get_response_data(self, request):
        """The same format as Django's autocomplete view, plus descriptions and icons."""
        term = request.GET.get("term", "").strip()
        page = request.GET.get("page", "")
        start = (max(int(page), 1) - 1) * self.page_size if page.isdecimal() else 0
        found = []
        if len(term) >= self.min_length:
            values = MultiValueDict(
                {name: request.GET.getlist(f"values.{name}") for name in self.depends_on}
            )
            results = self.search(request, term, values)
            end = start + self.page_size + 1
            # Slicing keeps a queryset from loading everything; generators have no slices.
            sliceable = hasattr(results, "__getitem__")
            found = list(results[start:end] if sliceable else islice(results, start, end))
        return {
            "results": [self._serialize(self.get_item(r)) for r in found[: self.page_size]],
            "pagination": {"more": len(found) > self.page_size},
        }

    def _serialize(self, item):
        data = {"id": str(item["value"]), "text": str(item["label"])}
        if description := item.get("description"):
            data["description"] = str(description)
        if icon := item.get("icon"):
            name, color = (icon, "") if isinstance(icon, str) else icon
            data["icon"] = icons.icon(name, color=color)
        return data

    def check(self):
        return []

    def _error(self, message):
        return checks.Error(
            f"The autocomplete '{type(self).__name__}' for '{self.field.name}' {message}",
            obj=type(self.model_admin),
            id="unchained.E004",
        )


class ModelAutocomplete(Autocomplete):
    """
    Searches the model a foreign key or many-to-many field points to. In a filter, the field may
    also be a reverse relation, which searches the model that points here.
    """

    request = None
    # Like ModelAdmin.search_fields. Defaults to those of the related model's admin.
    search_fields = None

    @property
    def model(self):
        return self.field.remote_field.model

    @property
    def related_admin(self):
        return self.admin_site._registry.get(self.model)

    @property
    def value_attr(self):
        return self.field.target_field.attname  # the primary key, or a ForeignKey's to_field

    def has_permission(self, request):
        return can_view(self.admin_site, request, self.model)

    def get_queryset(self, request, queryset, values):
        """Extend this to filter, order or optimize the suggestions."""
        return queryset

    def get_label(self, obj):
        return str(obj)

    def get_description(self, obj):
        """Muted text next to the label."""

    def get_icon(self, obj):
        """An icon name or emoji, or a tuple of that and a color."""

    def _choices(self, request, values):
        if related := self.related_admin:
            queryset = related.get_queryset(request)
        else:
            queryset = self.model._default_manager.all()
        if not isinstance(self.field, models.ForeignObjectRel):
            queryset = queryset.complex_filter(self.field.get_limit_choices_to())
        return self.get_queryset(request, queryset, values)

    def search(self, request, term, values):
        searcher = self.related_admin
        if self.search_fields is not None:
            # A bare ModelAdmin, for Django's search syntax and handling of duplicates.
            searcher = ModelAdmin(self.model, self.admin_site)
            searcher.search_fields = self.search_fields
        queryset = self._choices(request, values)
        queryset, duplicates = searcher.get_search_results(request, queryset, term)
        if duplicates:
            queryset = queryset.distinct()
        # Without an order, pages could overlap.
        return queryset if queryset.ordered else queryset.order_by("pk")

    def get_item(self, obj):
        return {
            "value": getattr(obj, self.value_attr),
            "label": self.get_label(obj),
            "description": self.get_description(obj),
            "icon": self.get_icon(obj),
        }

    def get_labels(self, values):
        # A filter may receive arbitrary IDs via a bookmarked URL. Resolve them
        # through the same restrictions as suggestions. The summary and the
        # widget share this request's labels, including any custom formatting.
        if self.request is None:
            return super().get_labels(values)
        key = tuple(values)
        if key in self._cache:
            return self._cache[key]
        lookup = {f"{self.value_attr}__in": sorted(values)}
        queryset = self._choices(self.request, MultiValueDict()).filter(**lookup)
        related = self.related_admin
        found = {
            str(getattr(obj, self.value_attr)): obj
            for obj in queryset
            if not related or related.has_view_permission(self.request, obj)
        }
        self._cache[key] = {v: self.get_label(found[v]) if v in found else v for v in values}
        return self._cache[key]

    def check(self):
        relations = (models.ForeignKey, models.ManyToManyField, models.ForeignObjectRel)
        if not isinstance(self.field, relations):
            return [self._error("needs a foreign key or many-to-many field.")]
        if self.search_fields is None and not getattr(self.related_admin, "search_fields", None):
            return [
                self._error(
                    f"must define 'search_fields', or the admin of '{self.model._meta.label}' must."
                )
            ]
        return []


def _render_combobox(select, attrs):
    data = {
        "data-empty": _("No matches"),
        "data-error": _("Couldn’t load the results."),
        "data-clear": _("Clear"),
        "data-remove": _("Remove"),
        **attrs,
    }
    if minimum := data.get("data-min-length"):
        data["data-short"] = _("Type at least %d characters.") % minimum
    return format_html("{}<u-combobox{}></u-combobox>", select, flatatt(data))


class ComboboxMixin:
    """
    A <select> with only the selected options, followed by the <u-combobox> that combobox.js
    turns into a search box. The select stays the form control, so Django's scripts for the
    add and change popups keep working.
    """

    def __init__(self, autocomplete, url=None, using=None):
        field = autocomplete.field
        super().__init__(field, autocomplete.admin_site, using=using)
        self.autocomplete = autocomplete  # shared by copies of the widget, and so is its cache
        self.url = url
        self.combobox_attrs = {}

    def get_url(self):
        """Django's own view, unless there is a custom one."""
        if self.url:
            return self.url
        opts = self.field.model._meta
        query = {
            "app_label": opts.app_label,
            "model_name": opts.model_name,
            "field_name": self.field.name,
        }
        return f"{super().get_url()}?{urlencode(query)}"

    def build_attrs(self, base_attrs, extra_attrs=None):
        # Skips the attributes for select2. Browsers restore selects on reload, but this one
        # may not have the option any more.
        attrs = super(DjangoAutocompleteMixin, self).build_attrs(base_attrs, extra_attrs)
        return {**attrs, "autocomplete": "off"}

    def get_selected(self, values):
        """(value, label) pairs."""
        if not values:
            return []
        if not isinstance(self.choices, ModelChoiceIterator):
            return self.autocomplete.get_labels(values).items()
        # The form's own queryset and labels, unless the autocomplete has its own labels.
        source = self.autocomplete
        custom = isinstance(source, ModelAutocomplete) and type(source) is not ModelAutocomplete
        label = source.get_label if custom else self.choices.field.label_from_instance
        attr = self.field.target_field.attname
        queryset = self.choices.queryset.using(self.db).filter(**{f"{attr}__in": sorted(values)})
        return [(getattr(obj, attr), label(obj)) for obj in fetch_once(queryset, source._cache)]

    def optgroups(self, name, value, attrs=None):
        values = [v for v in dict.fromkeys(value) if v]
        options = []
        if not self.allow_multiple_selected:
            options.append(self.create_option(name, "", "", not values, 0))
        for index, (option, label) in enumerate(self.get_selected(values), 1):
            options.append(self.create_option(name, option, label, True, index))
        return [(None, options, 0)]

    def render(self, name, value, attrs=None, renderer=None):
        source = self.autocomplete
        data = {
            "data-url": self.get_url(),
            # Reverse relations have no verbose_name.
            "data-label": str(getattr(self.field, "verbose_name", self.field.name)),
            **self.combobox_attrs,
        }
        if source.placeholder:
            data["data-placeholder"] = str(source.placeholder)
        if source.min_length:
            data["data-min-length"] = source.min_length
        if source.depends_on:
            data["data-depends-on"] = " ".join(source.depends_on)
        if self.is_required:
            data["data-required"] = True
        return _render_combobox(super().render(name, value, attrs, renderer), data)

    @property
    def media(self):
        return COMBOBOX_MEDIA


COMBOBOX_MEDIA = forms.Media(
    js=["unchained/combobox.js"], css={"screen": ["unchained/combobox.css"]}
)


class Combobox(ComboboxMixin, AutocompleteSelect):
    pass


class ComboboxMultiple(ComboboxMixin, AutocompleteSelectMultiple):
    pass


class UrlComboboxMixin:
    """
    For forms outside a ModelAdmin: suggestions come from a view of your own, which gets ``term``
    and ``page`` and answers like Django's autocomplete view.
    """

    def __init__(self, url, attrs=None, choices=(), min_length=0, placeholder=""):
        super().__init__(attrs, choices)
        self.url = url
        self.min_length = min_length
        self.placeholder = placeholder

    def use_required_attribute(self, initial):
        return not self.is_hidden  # Django's would run the query for the first choice

    def build_attrs(self, base_attrs, extra_attrs=None):
        return {**super().build_attrs(base_attrs, extra_attrs), "autocomplete": "off"}

    def get_selected(self, values):
        """(value, label) pairs. Only these are loaded, not every choice."""
        if not values:
            return []
        if not isinstance(self.choices, ModelChoiceIterator):
            return [choice for choice in self.choices if str(choice[0]) in values]
        field = self.choices.field
        try:
            queryset = self.choices.queryset.filter(
                **{f"{field.to_field_name or 'pk'}__in": values}
            )
        except (TypeError, ValueError, ValidationError):
            return []  # not an ID, which the form reports
        return [self.choices.choice(obj) for obj in queryset]

    def optgroups(self, name, value, attrs=None):
        values = [v for v in dict.fromkeys(value) if v]
        options = []
        if not self.allow_multiple_selected:
            options.append(self.create_option(name, "", "", not values, 0))
        for index, (option, label) in enumerate(self.get_selected(values), 1):
            options.append(self.create_option(name, option, label, True, index))
        return [(None, options, 0)]

    def render(self, name, value, attrs=None, renderer=None):
        data = {"data-url": str(self.url), "data-label": str(self.placeholder or name)}
        if self.placeholder:
            data["data-placeholder"] = str(self.placeholder)
        if self.min_length:
            data["data-min-length"] = self.min_length
        if self.is_required:
            data["data-required"] = True
        return _render_combobox(super().render(name, value, attrs, renderer), data)

    @property
    def media(self):
        return COMBOBOX_MEDIA


class UrlCombobox(UrlComboboxMixin, forms.Select):
    pass


class UrlComboboxMultiple(UrlComboboxMixin, forms.SelectMultiple):
    pass


class AutocompletesMixin:
    """For any inline or ModelAdmin. Adds ``autocompletes``, and replaces select2."""

    # {field name: Autocomplete class}
    autocompletes = {}

    def get_autocompletes(self, request):
        return self.autocompletes

    def get_autocomplete(self, request, field_name):
        """An instance of the field's own Autocomplete class, or None."""
        cls = self.get_autocompletes(request).get(field_name)
        return cls(self, self.opts.get_field(field_name)) if cls else None

    def get_autocomplete_url(self, name):
        """Inlines have no URLs, so theirs belong to the page they are on."""
        opts = self.opts
        if isinstance(self, InlineModelAdmin):
            opts = self.parent_model._meta
            name = f"{type(self).__name__.lower()}.{name}"
        return reverse(
            f"admin:{opts.app_label}_{opts.model_name}_autocomplete",
            args=(name,),
            current_app=self.admin_site.name,
        )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if "widget" not in kwargs:
            url = None
            if autocomplete := self.get_autocomplete(request, db_field.name):
                url = self.get_autocomplete_url(db_field.name)
            elif db_field.name in self.get_autocomplete_fields(request):
                autocomplete = ModelAutocomplete(self, db_field)
            if autocomplete:
                widget = ComboboxMultiple if db_field.many_to_many else Combobox
                kwargs["widget"] = widget(autocomplete, url, using=kwargs.get("using"))
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def check(self, **kwargs):
        errors = super().check(**kwargs)
        for name, cls in self.autocompletes.items():
            message = None
            try:
                field = self.opts.get_field(name)
            except FieldDoesNotExist:
                message = f"refers to '{name}', which is not a field of '{self.opts.label}'."
            else:
                if isinstance(field, models.ForeignObjectRel):
                    message = f"refers to '{name}', a reverse relation, which forms don't have."
                elif isinstance(cls, type) and issubclass(cls, Autocomplete):
                    errors += cls(self, field).check()
                else:
                    message = f"contains {cls!r}, which is not an Autocomplete class."
            if message:
                errors.append(_check_error(self, message))
        if self.autocompletes and isinstance(self, InlineModelAdmin):
            parent = self.admin_site._registry.get(self.parent_model)
            if parent and not isinstance(parent, AutocompleteViewMixin):
                message = f"needs {type(parent).__name__} to use 'unchained.admin.ModelAdmin'."
                errors.append(_check_error(self, message))
        return errors


def _check_error(model_admin, message):
    return checks.Error(
        f"The value of 'autocompletes' {message}", obj=type(model_admin), id="unchained.E004"
    )


class AutocompleteViewMixin(AutocompletesMixin):
    """Adds the view behind the custom autocompletes of a ModelAdmin, its inlines and filters."""

    def get_urls(self):
        opts = self.opts
        return [
            path(
                "autocomplete/<str:name>/",
                self.admin_site.admin_view(self.autocomplete_view),
                name=f"{opts.app_label}_{opts.model_name}_autocomplete",
            ),
            *super().get_urls(),
        ]

    def autocomplete_view(self, request, name):
        # "field", "inlineclass.field", "list_filter.field__path" or "list_parameter.name"
        scope, _dot, field_name = name.rpartition(".")
        allowed = self.has_view_permission(request) or self.has_add_permission(request)
        autocomplete = None
        if not scope:
            autocomplete = self.get_autocomplete(request, field_name)
        elif scope == FILTER_SCOPE:
            for item in self.get_list_filter(request):
                if isinstance(item, (tuple, list)) and item[0] == field_name:
                    field = get_fields_from_path(self.model, field_name)[-1]
                    cls = getattr(item[1], "autocomplete", False)
                    if cls is None and isinstance(field, models.ForeignObjectRel):
                        cls = ModelAutocomplete  # Django's view doesn't support these
                    if cls:
                        autocomplete = cls(self, field)
        elif scope == PARAMETER_SCOPE:
            for item in self.get_list_filter(request):
                if getattr(item, "parameter_name", None) == field_name:
                    if get_source := getattr(item, "get_source", None):
                        autocomplete = get_source(self)
        else:
            for cls in dict.fromkeys([*self.inlines, *self.get_inlines(request, None)]):
                if cls.__name__.lower() == scope and issubclass(cls, AutocompletesMixin):
                    inline = cls(self.model, self.admin_site)
                    autocomplete = inline.get_autocomplete(request, field_name)
                    allowed = allowed and (
                        inline.has_view_permission(request)
                        or inline.has_add_permission(request, None)
                    )
                    break
        if autocomplete is None:
            raise Http404
        if not (allowed and autocomplete.has_permission(request)):
            raise PermissionDenied
        return JsonResponse(autocomplete.get_response_data(request))
