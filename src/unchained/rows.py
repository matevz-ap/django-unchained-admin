"""
Change list cells, with the same output as Django's ``items_for_result``.

Django works out how to look up, format and link every cell from scratch. All of that is the
same for a whole column, so here it is decided once per column. Columns that don't fit a
common case are handed back to Django.
"""

import datetime
import re
from html import escape
from inspect import isfunction

import django
from django.contrib import admin
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.templatetags.admin_list import (
    ResultList,
    _coerce_field_name,
    items_for_result,
)
from django.contrib.admin.templatetags.admin_list import results as django_results
from django.contrib.admin.templatetags.admin_urls import add_preserved_filters
from django.contrib.admin.utils import display_for_field, display_for_value, quote
from django.contrib.admin.views.main import ChangeList
from django.core.exceptions import FieldDoesNotExist, ObjectDoesNotExist
from django.db import models
from django.urls import NoReverseMatch, reverse
from django.utils.html import conditional_escape
from django.utils.safestring import SafeString
from django.utils.translation import gettext as _

# Django 6.1 trims text, older versions only leave out text that is blank.
TRIMS_TEXT = django.VERSION >= (6, 1)
URL_SAFE = re.compile(r"[\w-]+", re.ASCII)
PK_MARK = "unchainedpk"
DATE_TYPES = (datetime.date, datetime.time)
# Implementations known to produce checkbox_renderer()'s HTML; admin.py adds its own.
CHECKBOX_METHODS = {admin.ModelAdmin.action_checkbox}


def _escape(value):
    return escape(value) if type(value) is str else conditional_escape(value)


def checkbox_renderer():
    """Same HTML as ModelAdmin.action_checkbox, without rendering a form widget per row."""
    label = str(_("Select this object for an action - {}"))

    def render(obj):
        return SafeString(
            f'<input type="checkbox" name="{ACTION_CHECKBOX_NAME}" value="{_escape(str(obj.pk))}"'
            f' class="action-select" aria-label="{label.format(_escape(str(obj)))}">'
        )

    return render


def _link_renderer(cl):
    """Return obj -> escaped change page URL, or "" when there is no such page."""
    context = {"preserved_filters": cl.preserved_filters, "opts": cl.opts}

    def slow(obj):
        try:
            return escape(add_preserved_filters(context, cl.url_for_result(obj)))
        except NoReverseMatch:
            return ""

    if type(cl).url_for_result is not ChangeList.url_for_result:
        return slow
    try:
        # Every row's URL differs only in the primary key, so reverse it once.
        url = reverse(
            f"admin:{cl.opts.app_label}_{cl.opts.model_name}_change",
            args=(PK_MARK,),
            current_app=cl.model_admin.admin_site.name,
        )
    except NoReverseMatch:
        return slow
    before, mark, after = escape(add_preserved_filters(context, url)).partition(PK_MARK)
    if not mark:
        return slow

    def fast(obj):
        pk = str(quote(getattr(obj, cl.pk_attname)))
        return f"{before}{pk}{after}" if URL_SAFE.fullmatch(pk) else slow(obj)

    return fast


def _field_formatter(field, empty, linked):
    """value -> display value. Falls through to Django's display_for_field."""

    def default(value):
        return display_for_field(value, field, empty, avoid_link=linked)

    if field.name == "password":
        return default
    if isinstance(field.remote_field, models.ManyToOneRel):
        return lambda value: empty if value is None else value
    if field.flatchoices or type(field) in (models.BooleanField, models.DateField):
        seen = {}  # few distinct values per page

        def memoized(value):
            try:
                return seen[value]
            except KeyError:
                result = seen[value] = default(value)
                return result
            except TypeError:  # unhashable
                return default(value)

        return memoized
    if type(field) in (models.CharField, models.TextField):

        def text(value):
            if type(value) is not str:
                return default(value)
            stripped = value.strip()
            return (stripped if TRIMS_TEXT else value) if stripped else empty

        return text
    return default


def _display(cl, name, linked):
    """
    Return obj -> (display value, extra CSS class) for a column, or None if the column needs
    Django's own lookup.
    """
    empty = cl.model_admin.get_empty_value_display()
    try:
        field = cl.model._meta.get_field(name)
    except FieldDoesNotExist:
        pass
    else:
        if not field.concrete or field.many_to_many or field.name != name:
            return None
        nowrap = ""
        if field.auto_created:

            def format_value(value):
                return display_for_value(value, empty)
        else:
            format_value = _field_formatter(field, empty, linked)
            if isinstance(field, (models.DateField, models.TimeField, models.ForeignKey)):
                nowrap = " nowrap"

        def from_field(obj):
            try:
                value = getattr(obj, name)
            except ObjectDoesNotExist:
                return empty, ""
            return format_value(value), nowrap

        return from_field

    if callable(name):
        attr = call = name
    elif name != "__str__" and hasattr(cl.model_admin, name):
        attr = call = getattr(cl.model_admin, name)
        if not callable(attr):
            return None
    elif isfunction(attr := getattr(cl.model, name, None)):

        def call(obj):
            return getattr(obj, name)()
    else:
        return None  # properties, "relation__field" paths, ...

    empty_value = getattr(attr, "empty_value_display", empty)
    boolean = getattr(attr, "boolean", False)

    def from_call(obj):
        try:
            value = call(obj)
        except ObjectDoesNotExist:
            return empty, ""
        if type(value) is SafeString and value and not boolean:
            return value, ""
        if isinstance(value, str) and not value.strip():
            value = ""
        nowrap = " nowrap" if isinstance(value, DATE_TYPES) else ""
        return display_for_value(value, empty_value, boolean), nowrap

    return from_call


def _django_cell(cl, name):
    """Let Django render one unlinked column, through a change list that has only that one."""
    single = object.__new__(type(cl))
    single.__dict__.update(cl.__dict__, list_display=[name], list_display_links=None)
    return lambda obj: next(items_for_result(single, obj, None))


def _columns(cl):
    """One obj -> cell HTML function per column, or None to let Django render the table."""
    link = _link_renderer(cl)
    columns = []
    first = True
    for index, name in enumerate(cl.list_display):
        links = cl.list_display_links
        linked = links is not None and ((first and not links) or name in links)
        tag = "th" if linked and first else "td"
        first = first and not linked
        if name == "action_checkbox" and not linked:
            method = getattr(cl.model_admin.action_checkbox, "__func__", None)
            if method in CHECKBOX_METHODS:
                columns.append(_checkbox_cell(checkbox_renderer()))
            else:
                columns.append(_django_cell(cl, name))
            continue
        display = _display(cl, name, linked)
        if display is None:
            if linked:
                return None
            columns.append(_django_cell(cl, name))
            continue
        css_class = f"field-{_coerce_field_name(name, index)}"
        columns.append(_cell(tag, css_class, display, link if linked else None))
    return columns


def _checkbox_cell(render):
    return lambda obj: SafeString(f'<td class="action-checkbox">{render(obj)}</td>')


def _cell(tag, css_class, display, link):
    def render(obj):
        value, extra = display(obj)
        html = _escape(value)
        if link and (url := link(obj)):
            html = f'<a href="{url}">{html}</a>'
        return SafeString(f'<{tag} class="{css_class}{extra}">{html}</{tag}>')

    return render


def results(cl):
    """Replacement for ``django.contrib.admin.templatetags.admin_list.results``."""
    # Form rows and popups are small and have markup of their own.
    columns = None if cl.formset or cl.is_popup else _columns(cl)
    if columns is None:
        return list(django_results(cl))
    return [
        ResultList(None, [column(obj) for column in columns])
        if type(obj) is cl.model
        else ResultList(None, items_for_result(cl, obj, None))  # e.g. polymorphic querysets
        for obj in cl.result_list
    ]
