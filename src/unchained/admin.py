"""
Optional extras. The theme styles plain ``django.contrib.admin.ModelAdmin`` classes; use
these classes (or the mixins) for grouped change lists, row panels, row and list actions, custom
autocompletes and fewer queries.
"""

from copy import copy
from functools import lru_cache, partial
from itertools import groupby

from django.contrib import admin
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.options import IS_POPUP_VAR, IncorrectLookupParameters
from django.contrib.admin.utils import unquote
from django.contrib.admin.views.main import ERROR_FLAG
from django.core import checks
from django.core.exceptions import BadRequest, FieldDoesNotExist, PermissionDenied
from django.core.paginator import Paginator
from django.db import models
from django.db.models import Case, Count, Q, Value, When, prefetch_related_objects
from django.forms.models import ModelChoiceField, ModelChoiceIterator
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse
from django.template.loader import render_to_string
from django.urls import path
from django.utils.formats import number_format
from django.utils.text import capfirst

from . import page_menus, rows
from .actions import DialogForm, Location, action, check_actions, field_name, get_actions
from .autocomplete import (
    Autocomplete,
    AutocompletesMixin,
    AutocompleteViewMixin,
    ModelAutocomplete,
    UrlCombobox,
    UrlComboboxMultiple,
    fetch_once,
)
from .compat import ActionLocation, ActionLocationMixin
from .conditions import check_conditional_fields
from .filters import check_filters
from .list_views import check_list_views
from .panels import Panel, TablePanel, check_panels

__all__ = [
    "ActionLocation",
    "Autocomplete",
    "AutocompletesMixin",
    "DialogForm",
    "ModelAdmin",
    "ModelAutocomplete",
    "Panel",
    "SharedChoicesMixin",
    "StackedInline",
    "TablePanel",
    "TabularInline",
    "UnchainedMixin",
    "UrlCombobox",
    "UrlComboboxMultiple",
    "action",
]


SHEET_VAR = "_sheet"
# Tells sheet.js to close the sheet and refresh the list, which then shows any messages.
SHEET_DONE = "<!DOCTYPE html><html data-sheet-done><title></title></html>"


class ChangeListMixin:
    _filters = None
    # With ModelAdmin.list_count off, the number of rows up to this page if there are more.
    # result_count is then only the number of rows known to exist.
    more_than = None

    def get_filters(self, request):
        """
        Built once per change list. With facet counts on, Django rebuilds every filter for
        every filter, repeating the queries for their choices each time.
        """
        if self._filters is None:
            self._filters = super().get_filters(request)
        return self._filters

    def get_results(self, request):
        if _requested(request, self.model_admin):
            return  # The filtered queryset is ready. Don't fetch the page too.
        if self.model_admin.list_count is True:
            self.get_counted_results(request)
        else:
            self.get_uncounted_results()

    def get_counted_results(self, request):
        super().get_results(request)

    def get_uncounted_results(self):
        # One row more than the page shows tells whether there is a next page.
        low = (self.page_num - 1) * self.list_per_page
        high = low + self.list_per_page
        if low < 0:
            raise IncorrectLookupParameters
        found = self.fetch(low, high + 1)
        if low and not found:
            raise IncorrectLookupParameters
        self.result_count = low + len(found)
        self.more_than = high if self.result_count > high else None
        self.multi_page = bool(low or self.more_than)
        # Still an ordered queryset for list_editable, without running it again.
        self.result_list = self.queryset[low:high]
        self.result_list._result_cache = found[: self.list_per_page]
        self.result_list._prefetch_done = True
        # Links the pages up to the next one. Not the admin class's own paginator, which may
        # calculate the count in its own way.
        self.paginator = Paginator(self.queryset, self.list_per_page)
        self.paginator.count = self.result_count
        self.show_all = self.can_show_all = False
        self.show_full_result_count, self.full_result_count = False, None
        self.show_admin_actions = True

    def fetch(self, low, high):
        """The rows of a slice of the list, when they aren't counted."""
        return list(self.queryset[low:high])

    def get_totals_queryset(self, request):
        """The rows of all pages, for ``ModelAdmin.get_list_totals()``."""
        root = self.model_admin.get_list_totals_queryset(request)
        if root is None:
            return self.queryset.order_by()
        # Filter and search the other queryset like the list. Not on this object, because
        # get_queryset() sets attributes, and unsorted, because the list may be sorted by an
        # annotation that the other queryset leaves out.
        changelist = copy(self)
        changelist.root_queryset = root
        changelist.get_ordering = lambda request, queryset: []
        return changelist.get_queryset(request)


class GroupedChangeListMixin(ChangeListMixin):
    """Orders the change list by ``ModelAdmin.list_group_by`` first and counts each group."""

    rank = None  # the expression that sorts rows in the order of the field's choices
    totals = None  # {value: total} over all pages, when known before the rows are fetched

    @property
    def group_field(self):
        return self.lookup_opts.get_field(self.model_admin.list_group_by)

    @property
    def is_ranked(self):
        """Whether the list can be read group by group, in the order of the choices."""
        query = self.queryset.query
        ranked = self.rank is not None and query.order_by[:1] == (self.rank,)
        return ranked and not (query.annotations or query.distinct)

    def fetch(self, low, high):
        """
        Reads one group after the other until the page is full. Sorting by the rank would read
        the whole table, which is as slow as counting it.
        """
        if not self.is_ranked:
            return super().fetch(low, high)
        name = self.group_field.name
        values = list(dict.fromkeys(v for v, _ in self.group_field.flatchoices if v is not None))
        by_group = self.queryset.order_by(*self.queryset.query.order_by[2:])  # no rank and field
        groups = [by_group.filter(**{name: value}) for value in values]
        groups.append(self.queryset.filter(~Q(**{f"{name}__in": values})))
        skip, missing, found = low, high - low, []
        for group in groups:
            chunk = list(group[skip : skip + missing])
            if chunk:
                found += chunk
                missing -= len(chunk)
                skip = 0
                if not missing:
                    break
            elif skip:  # the page starts in a later group
                skip -= group.order_by()[:skip].count()
        return found

    def get_counted_results(self, request):
        if self.is_ranked:
            # The group totals add up to the number of rows, so they replace the paginator's
            # count query. Copies of the queryset don't inherit this. It has to be a method:
            # the paginator calls len() for a plain function, which would load every row.
            self.totals = self.group_counts(None)
            self.queryset.count = self.total_count
        super().get_counted_results(request)
        if self.totals is not None and type(self.paginator).page is Paginator.page:
            self.result_list = self.narrow(self.result_list)

    def total_count(self):
        return sum(self.totals.values())

    def narrow(self, page):
        """
        Limit a page to the groups it shows. The database then reads those through an index
        on the group field, instead of sorting the whole table by an expression.
        """
        low, high = page.query.low_mark, page.query.high_mark
        if high is None:
            return page  # not paginated
        values, skipped, end = [], 0, 0
        for value in dict(self.group_field.flatchoices):
            total = self.totals.get(value, 0) if value is not None else 0
            start, end = end, end + total
            if end <= low:
                skipped = end
            elif start < high and total:
                values.append(value)
        if not values or end < high:
            return page  # reaches rows whose value isn't one of the choices
        name = self.group_field.name
        if len(values) == 1:
            queryset = self.queryset.filter(**{name: values[0]})
            queryset = queryset.order_by(*queryset.query.order_by[2:])  # minus rank and field
        else:
            queryset = self.queryset.filter(**{f"{name}__in": values})
        return queryset[low - skipped : high - skipped]

    def get_ordering(self, request, queryset):
        field = self.group_field
        ordering = super().get_ordering(request, queryset)
        if field.is_relation:
            # Related Meta.ordering first; the raw id keeps same-named groups apart.
            return [field.name, field.attname, *ordering]
        if field.flatchoices:
            whens = [
                When(**{field.name: value}, then=Value(position))
                for position, (value, _label) in enumerate(field.flatchoices)
                if value is not None
            ]
            self.rank = Case(*whens, default=Value(len(whens)), output_field=models.IntegerField())
            return [self.rank, field.name, *ordering]
        return [field.name, *ordering]

    def group_counts(self, values):
        """{value: total} over all pages, in a single query."""
        attname = self.group_field.attname
        queryset = self.queryset.order_by()
        if queryset.query.annotations or queryset.query.distinct:
            # Existing annotations would leak into GROUP BY.
            queryset = self.model._base_manager.using(queryset.db).filter(
                pk__in=queryset.values("pk")
            )
        if values is not None:
            condition = Q(**{f"{attname}__in": [v for v in values if v is not None]})
            if None in values:
                condition |= Q(**{f"{attname}__isnull": True})
            queryset = queryset.filter(condition)
        return dict(queryset.values_list(attname).annotate(n=Count("pk")).order_by())

    def get_groups(self, rows):
        """
        Split rendered ``rows`` (parallel to ``result_list``) into
        ``{"value", "label", "count", "rows"}`` dicts. The count is None if it isn't known.
        """
        field = self.group_field
        pairs = zip(self.result_list, rows, strict=True)
        shown = []
        for value, chunk in groupby(pairs, key=lambda p: getattr(p[0], field.attname)):
            chunk = list(chunk)
            shown.append((value, chunk[0][0], [row for _obj, row in chunk]))

        choices = dict(field.flatchoices or ())
        if field.is_relation and not choices:
            # Only the first object of a group needs its label. This is a no-op
            # for relations already loaded by select_related or prefetch_related.
            prefetch_related_objects([obj for _, obj, _ in shown], field.name)
        if isinstance(field, models.BooleanField) and not choices:
            choices = {False: "No", True: "Yes"}

        # On a single-page list every total is already on the page.
        if self.multi_page and self.model_admin.list_count is not True:
            counts = dict.fromkeys(value for value, _obj, _rows in shown)  # unknown
        elif self.totals is not None:
            counts = self.totals
        elif self.multi_page and not self.show_all:
            counts = self.group_counts(None if choices else [value for value, _obj, _rows in shown])
        else:
            counts = {value: len(chunk) for value, _obj, chunk in shown}

        def label(value, obj):
            if value in choices:
                return choices[value]
            if value is None or value == "":
                return f"No {field.verbose_name}"
            return getattr(obj, field.name) if field.is_relation else value

        groups = [
            {
                "value": value,
                "label": capfirst(str(label(value, obj))),
                "count": counts.get(value, len(chunk)),
                "rows": chunk,
            }
            for value, obj, chunk in shown
        ]
        if choices and self._show_empty_groups():
            by_value = {g["value"]: g for g in groups}
            empty = [
                by_value.pop(v, {"value": v, "label": capfirst(str(text)), "count": 0, "rows": []})
                for v, text in choices.items()
            ]
            groups = empty + list(by_value.values())
        return groups

    def _show_empty_groups(self):
        # With several pages, a missing group is usually on another page, not empty.
        filtered = any(key.startswith(self.group_field.name) for key in self.filter_params)
        return not filtered and (self.show_all or not self.multi_page)


@lru_cache
def _change_list_class(mixin, base):
    return type(mixin.__name__.removesuffix("Mixin"), (mixin, base), {})


class SharedChoices(ModelChoiceIterator):
    """Choices of a model field that are fetched once for all copies of the form field."""

    def __init__(self, field, cache):
        super().__init__(field)
        self.cache = cache

    def __iter__(self):
        if self.field.empty_label is not None:
            yield ("", self.field.empty_label)
        # A form may narrow its own copy of the queryset, so this shares by query.
        for obj in fetch_once(self.queryset, self.cache):
            yield self.choice(obj)


class SharedChoicesMixin:
    """
    For any ModelAdmin or inline. Django runs the query behind a foreign key's dropdown again
    for every row of an inline or ``list_editable`` list; this runs it once per request.
    """

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        # Called on every request, so the cache lives as long as the request's form classes.
        if isinstance(field, ModelChoiceField) and field.iterator is ModelChoiceIterator:
            field.iterator = partial(SharedChoices, cache={})
        return field


def _requested(request, model_admin):
    """The part of the list that is asked for on its own: "count", "totals" or None."""
    if request.method != "GET":
        return None
    offered = {
        "count": model_admin.list_count == "on_demand",
        "totals": model_admin.list_totals_lazy,
    }
    part = request.headers.get("X-Unchained")
    return part if offered.get(part) else None


class UnchainedMixin(AutocompleteViewMixin, SharedChoicesMixin, ActionLocationMixin):
    # Icon name or emoji shown in the sidebar and page header.
    icon = None
    # A field name: choices, foreign key, boolean or any plain column.
    list_group_by = None
    # {field value: "icon"} or {field value: ("icon", "color")}
    list_group_icons = {}
    # Panel classes, shown below a row when it is opened.
    list_panels = []
    list_panels_open = False
    # {"label": aggregate}, shown above the list for the rows of all pages.
    list_totals = {}
    # Load the totals after the page, so that slow ones don't hold up the list.
    list_totals_lazy = False
    # False skips the total. "on_demand" offers it when the user clicks the count.
    list_count = True
    # {"label": {"query string parameter": value}}, links above the list. See list_views.py
    list_views = {}
    # {"field": {"other field": value or [values]}}, see conditions.py
    conditional_fields = {}
    # Open change forms in a sheet over the list, instead of leaving it.
    change_form_sheet = False
    # These have no default here, because plain ModelAdmin classes may set them too:
    # warn_unsaved = False turns off UNCHAINED["WARN_UNSAVED"] for one admin class, and
    # sidebar_badge(self, request) returns the count shown next to the model in the sidebar.
    # list_filter_visible = 5 overrides UNCHAINED["LIST_FILTER_VISIBLE"] for one admin class. It
    # has no default here, because None means showing every filter.
    # list_before_template is included above a list's toolbar, change_form_before_template and
    # change_form_after_template around a change form.
    # The theme doesn't show the unfiltered total, so don't count the whole table for it.
    show_full_result_count = False

    def action_checkbox(self, obj):
        """Same HTML as Django's, without rendering a form widget for every row."""
        return rows.checkbox_renderer()(obj)

    def get_changelist(self, request, **kwargs):
        base = super().get_changelist(request, **kwargs)
        return _change_list_class(
            GroupedChangeListMixin if self.list_group_by else ChangeListMixin, base
        )

    def get_list_totals_queryset(self, request):
        """
        The queryset to calculate totals from, before the list's filters and search are applied
        to it. None uses the list's own, with any annotations of ``get_queryset()``.
        """
        return None

    def get_list_totals(self, request, queryset):
        """{label: value} for the filtered ``queryset``, in a single query."""
        if not self.list_totals:
            return {}
        # Labels may have spaces, which aliases can't.
        aliases = {f"list_total_{i}": label for i, label in enumerate(self.list_totals)}
        values = queryset.aggregate(
            **dict(zip(aliases, self.list_totals.values(), strict=True)),
        )
        return {label: values[alias] for alias, label in aliases.items()}

    def get_changeform_initial_data(self, request):
        """Adding from a list that is about an object fills in that object."""
        initial = super().get_changeform_initial_data(request)
        return {**page_menus.get_initial(request, self.opts), **initial}

    def get_list_views(self, request):
        return self.list_views

    def get_list_panels(self, request):
        return self.list_panels

    def get_panels(self, request):
        """Instances of the panels this user may open."""
        panels = [panel(self) for panel in self.get_list_panels(request)]
        return [panel for panel in panels if panel.has_permission(request)]

    def get_urls(self):
        opts = self.model._meta
        return [
            path(
                "<path:object_id>/panels/<str:name>/",
                self.admin_site.admin_view(self.panel_view),
                name=f"{opts.app_label}_{opts.model_name}_panel",
            ),
            path(
                "<path:object_id>/actions/",
                self.admin_site.admin_view(self.row_actions_view),
                name=f"{opts.app_label}_{opts.model_name}_row_actions",
            ),
            *super().get_urls(),
        ]

    def panel_view(self, request, object_id, name):
        """The content of one panel, for htmx."""
        panel = next((p for p in self.get_panels(request) if p.get_name() == name), None)
        obj = self.get_object(request, unquote(object_id)) if panel else None
        if obj is None:
            raise Http404
        if not self.has_view_permission(request, obj):
            raise PermissionDenied
        return HttpResponse(panel.render(request, obj))

    def get_visible_object(self, request, object_id):
        obj = self.get_object(request, object_id)
        if obj is None:
            raise Http404
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        return obj

    def row_actions_view(self, request, object_id):
        """The menu of one row, with the actions allowed for its object."""
        obj = self.get_visible_object(request, unquote(object_id))
        context = {
            "actions": get_actions(self, request, Location.ROW, obj),
            "field": field_name(Location.ROW),
            "hidden": [(ACTION_CHECKBOX_NAME, obj.pk)],
        }
        return HttpResponse(render_to_string("unchained/row_menu.html", context, request))

    def change_view(self, request, object_id, form_url="", extra_context=None):
        if not self.change_form_sheet or SHEET_VAR not in request.GET:
            return super().change_view(request, object_id, form_url, extra_context)
        # In the URL, _popup leaves out what doesn't fit in the sheet. In the form it would also
        # skip the message, and answer to a window that isn't there.
        if IS_POPUP_VAR in request.POST:
            request.POST = request.POST.copy()
            del request.POST[IS_POPUP_VAR]
        # Django adds the list's filters to this. Without a URL, that would drop the sheet's own.
        form_url = form_url or request.get_full_path()
        response = super().change_view(request, object_id, form_url, extra_context)
        if 300 <= response.status_code < 400:  # saved, or the object is gone
            response = HttpResponse(SHEET_DONE)
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        return response

    def changelist_view(self, request, extra_context=None):
        if part := _requested(request, self):
            if not self.has_view_or_change_permission(request):
                raise PermissionDenied
            try:
                cl = self.get_changelist_instance(request)
            except IncorrectLookupParameters as error:
                raise BadRequest from error
            if part == "totals":
                return HttpResponse(
                    render_to_string("unchained/list_totals.html", {"cl": cl}, request)
                )
            count = cl.queryset.count()
            name = self.opts.verbose_name if count == 1 else self.opts.verbose_name_plural
            return JsonResponse({"count": count, "label": f"{number_format(count)} {name}"})
        if request.method == "POST":
            for location in Location:
                if field_name(location) in request.POST:
                    return self.run_location_action(request, location)
        return super().changelist_view(request, extra_context)

    def run_location_action(self, request, location):
        """Run an action of a row or of the list. They are posted to the change list's URL."""
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        if location is Location.ROW:
            selected = request.POST.getlist(ACTION_CHECKBOX_NAME)
            if len(selected) != 1 or request.POST.get("ROW-select_across"):
                raise BadRequest
            obj = self.get_visible_object(request, selected[0])
            queryset = self.get_queryset(request).filter(pk=obj.pk)
        else:
            try:
                queryset = self.get_changelist_instance(request).queryset
            except IncorrectLookupParameters:
                return HttpResponseRedirect(f"{request.path}?{ERROR_FLAG}=1")
        response = self.response_action(request, queryset, action_location=location)
        return response or HttpResponseRedirect(request.get_full_path())

    def check(self, **kwargs):
        errors = super().check(**kwargs) + check_panels(self) + check_filters(self)
        errors += check_actions(self) + check_conditional_fields(self)
        errors += check_list_views(self)
        if not isinstance(self.list_count, bool) and self.list_count != "on_demand":
            errors.append(
                checks.Error(
                    "The value of 'list_count' must be True, False or 'on_demand'.",
                    obj=self.__class__,
                    id="unchained.E011",
                )
            )
        if not isinstance(self.list_totals, dict) or not all(
            getattr(total, "contains_aggregate", False) for total in self.list_totals.values()
        ):
            errors.append(
                checks.Error(
                    "The value of 'list_totals' must be a dictionary of labels and aggregates.",
                    hint='For example {"Revenue": Sum("amount")}.',
                    obj=self.__class__,
                    id="unchained.E006",
                )
            )
        if self.list_group_by:
            try:
                field = self.model._meta.get_field(self.list_group_by)
                valid = field.concrete and not field.many_to_many
            except FieldDoesNotExist:
                valid = False
            if not valid:
                errors.append(
                    checks.Error(
                        f"The value of 'list_group_by' refers to '{self.list_group_by}', which is "
                        f"not a concrete field of '{self.model._meta.label}'.",
                        obj=self.__class__,
                        id="unchained.E001",
                    )
                )
        return errors


class ModelAdmin(UnchainedMixin, admin.ModelAdmin):
    pass


class TabularInline(AutocompletesMixin, SharedChoicesMixin, admin.TabularInline):
    pass


class StackedInline(AutocompletesMixin, SharedChoicesMixin, admin.StackedInline):
    pass


rows.CHECKBOX_METHODS.add(UnchainedMixin.action_checkbox)
