"""
Panels: details that unfold below a change list row (``ModelAdmin.list_panels``).

A lazy panel adds nothing to the rows except the button that opens it. Its placeholder is
written once per page, and htmx fetches the content when a row is opened.
"""

from django.contrib.admin.utils import (
    display_for_field,
    display_for_value,
    label_for_field,
    lookup_field,
    quote,
)
from django.contrib.auth import get_permission_codename
from django.core import checks
from django.core.exceptions import FieldDoesNotExist, ObjectDoesNotExist
from django.db import models
from django.db.models import Prefetch, prefetch_related_objects
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.text import camel_case_to_spaces
from django.utils.translation import gettext as _

PK_MARK = "__pk__"  # replaced by unchained.js


def can_view(admin_site, request, model):
    """Asks the model's admin, or without one, the user's permissions."""
    if model_admin := admin_site._registry.get(model):
        return model_admin.has_view_permission(request)
    opts = model._meta
    return any(
        request.user.has_perm(f"{opts.app_label}.{get_permission_codename(action, opts)}")
        for action in ("view", "change")
    )


class Panel:
    """Renders ``template_name`` with the row's ``object``."""

    title = None
    template_name = None
    # Fetch the content when the row is opened. False renders it into the page for every row.
    lazy = True

    def __init__(self, model_admin):
        self.model_admin = model_admin
        self.model = model_admin.model
        self.admin_site = model_admin.admin_site

    @classmethod
    def get_name(cls):
        """Identifies the panel in its URL."""
        return cls.__name__.lower()

    def get_title(self):
        return self.title or camel_case_to_spaces(type(self).__name__.removesuffix("Panel"))

    def has_permission(self, request):
        """Whether to offer the panel at all. Viewing the row's object is always required."""
        return True

    def prefetch(self, request, objects):
        """
        Called once with all the page's rows before a panel that isn't lazy is rendered for
        each of them. Fetch what the panel needs here to avoid a query per row.
        """

    def get_context(self, request, obj):
        return {"object": obj, "panel": self}

    def render(self, request, obj):
        content = render_to_string(self.template_name, self.get_context(request, obj), request)
        return self._wrap({"content": content})

    def render_placeholder(self):
        opts = self.model._meta
        url = reverse(
            f"admin:{opts.app_label}_{opts.model_name}_panel",
            args=(PK_MARK, self.get_name()),
            current_app=self.admin_site.name,
        )
        return self._wrap({"url": url})

    def _wrap(self, context):
        return render_to_string("unchained/panel.html", {"title": self.get_title(), **context})

    def check(self):
        if not self.template_name:
            return [self._error("must define 'template_name'.")]
        return []

    def _error(self, message):
        name = type(self).__name__
        return checks.Error(
            f"The panel '{name}' {message}", obj=type(self.model_admin), id="unchained.E003"
        )


class TablePanel(Panel):
    """A table of related objects."""

    template_name = "unchained/table_panel.html"
    # The attribute that leads from the row's object to the related ones, e.g. "comment_set".
    related_name = None
    # Like list_display: fields, or methods of the panel or the related model.
    fields = ["__str__"]
    max_rows = 20

    @property
    def related_model(self):
        for field in self.model._meta.get_fields():
            if field.one_to_many or field.many_to_many:
                reverse_side = field.auto_created and not field.concrete
                name = field.get_accessor_name() if reverse_side else field.name
                if name == self.related_name:
                    return field.related_model
        return None

    def get_title(self):
        return self.title or self.related_model._meta.verbose_name_plural

    def has_permission(self, request):
        return can_view(self.admin_site, request, self.related_model)

    def get_queryset(self, request, queryset):
        """Extend this to filter, order or optimize the related objects."""
        # Without this, every foreign key cell would be a query.
        if names := [name for name in self.fields if self._is_foreign_key(name)]:
            queryset = queryset.select_related(*names)
        return queryset

    @property
    def _prefetched(self):
        return f"_unchained_{self.get_name()}"

    def prefetch(self, request, objects):
        related = self.related_model
        related_admin = self.admin_site._registry.get(related)
        base = (
            related_admin.get_queryset(request) if related_admin else related._default_manager.all()
        )
        queryset = self.get_queryset(request, base)
        # Django applies the limit to each object, not to all of them together.
        queryset = queryset[: self.max_rows + 1]
        lookup = Prefetch(self.related_name, queryset, to_attr=self._prefetched)
        prefetch_related_objects(objects, lookup)

    def _related_objects(self, request, obj):
        found = getattr(obj, self._prefetched, None)
        if found is None:
            queryset = getattr(obj, self.related_name).all()
            if related_admin := self.admin_site._registry.get(self.related_model):
                allowed = related_admin.get_queryset(request)
                queryset = queryset.filter(pk__in=allowed.values("pk"))
            queryset = self.get_queryset(request, queryset)
            found = list(queryset[: self.max_rows + 1])
        return found

    def _is_foreign_key(self, name):
        try:
            field = self.related_model._meta.get_field(name)
        except FieldDoesNotExist:
            return False
        return field.name == name and isinstance(field, models.ForeignKey)

    def get_context(self, request, obj):
        related = self.related_model
        found = self._related_objects(request, obj)
        related_admin = self.admin_site._registry.get(related)
        if related_admin:
            found = [item for item in found if related_admin.has_view_permission(request, item)]
        rows = []
        for item in found[: self.max_rows]:
            cells = [self._cell(name, item) for name in self.fields]
            if related_admin and (url := self._change_url(item)):
                cells[0] = format_html('<a href="{}">{}</a>', url, cells[0])
            rows.append(cells)
        return {
            **super().get_context(request, obj),
            "headers": [label_for_field(name, related, self) for name in self.fields],
            "rows": rows,
            "more": len(found) > self.max_rows,
        }

    def _cell(self, name, item):
        empty = self.model_admin.get_empty_value_display()
        try:
            field, attr, value = lookup_field(name, item, self)
        except ObjectDoesNotExist:
            return empty
        if field is None:
            empty = getattr(attr, "empty_value_display", empty)
            return display_for_value(value, empty, getattr(attr, "boolean", False))
        if isinstance(field.remote_field, models.ManyToOneRel):
            return empty if value is None else str(value)
        return display_for_field(value, field, empty, avoid_link=True)

    def _change_url(self, item):
        opts = item._meta
        try:
            return reverse(
                f"admin:{opts.app_label}_{opts.model_name}_change",
                args=(quote(item.pk),),
                current_app=self.admin_site.name,
            )
        except NoReverseMatch:
            return ""

    def check(self):
        related = self.related_model
        if related is None:
            return [
                self._error(
                    f"has related_name '{self.related_name}', which does not lead to several "
                    f"objects from '{self.model._meta.label}'."
                )
            ]
        errors = []
        for name in self.fields:
            try:
                label_for_field(name, related, self)
            except AttributeError:
                errors.append(
                    self._error(
                        f"shows '{name}', which is not an attribute of the panel "
                        f"or of '{related._meta.label}'."
                    )
                )
        return errors


def check_panels(model_admin):
    errors, names = [], set()
    for cls in model_admin.list_panels:
        if not (isinstance(cls, type) and issubclass(cls, Panel)):
            message = f"'list_panels' contains {cls!r}, which is not a Panel class."
        elif cls.get_name() in names:
            message = f"'list_panels' contains two panels named '{cls.__name__}'."
        else:
            names.add(cls.get_name())
            errors += cls(model_admin).check()
            continue
        errors.append(checks.Error(message, obj=type(model_admin), id="unchained.E002"))
    return errors


def add_to_rows(cl, request, results):
    """
    Add the button that opens the panels to each of the rendered ``results``. Returns the
    placeholders for unchained.js to copy below an opened row, or "" without any panels.
    """
    get_panels = getattr(cl.model_admin, "get_panels", None)
    if get_panels is None or cl.is_popup or not (panels := get_panels(request)):
        return ""
    # Open panels render together so TablePanel can prefetch the whole page.
    expanded = cl.model_admin.list_panels_open
    placeholders = [
        panel.render_placeholder() if panel.lazy and not expanded else None for panel in panels
    ]
    all_lazy = None not in placeholders
    before, after = (
        '<td class="row-toggle"><button type="button" value="',
        # The CSS draws the icon, which keeps long lists small.
        f'" aria-expanded="{str(expanded).lower()}" aria-label="{_("Details")}"></button></td>',
    )
    allowed = [cl.model_admin.has_view_permission(request, obj) for obj in cl.result_list]
    if objects := [obj for obj, ok in zip(cl.result_list, allowed, strict=True) if ok]:
        for panel in panels:
            if expanded or not panel.lazy:
                panel.prefetch(request, objects)
    for obj, row, ok in zip(cl.result_list, results, allowed, strict=True):
        if not ok:
            row.insert(0, mark_safe('<td class="row-toggle"></td>'))
            continue
        pk = quote(getattr(obj, cl.pk_attname))
        row.insert(0, format_html("{}{}{}", mark_safe(before), pk, mark_safe(after)))
        if not all_lazy:
            row.panels = format_html(
                '<tr class="panels"{}><td colspan="{}"><div>{}</div></td></tr>\n',
                "" if expanded else " hidden",
                len(row),
                mark_safe(
                    "".join(
                        placeholder or panel.render(request, obj)
                        for panel, placeholder in zip(panels, placeholders, strict=True)
                    )
                ),
            )
    return mark_safe("".join(placeholders)) if all_lazy else ""
