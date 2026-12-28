"""
Admin actions with an icon, a color, more places to appear in, and a dialog that asks for
confirmation or shows a form first.

They are still Django actions: the function takes ``(model_admin, request, queryset)``, and
Django validates and runs it. A dialog is a normal intermediate page, like the one of "Delete
selected"; unchained.js asks for only its content and shows that in a ``<dialog>``.
"""

import enum
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from inspect import signature
from urllib.parse import urlsplit

from django import forms
from django.contrib import admin
from django.contrib.admin.options import ActionLocation
from django.contrib.admin.utils import model_format_dict
from django.core import checks
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.utils.inspect import get_func_args
from django.utils.translation import gettext as _

DIALOG_HEADER = "X-Unchained-Dialog"  # "open" or "validate"
CONFIRM = "_confirm"


class Location(enum.Enum):
    """The places that Django doesn't have."""

    ROW = "ROW"
    LIST = "LIST"


LOCATIONS = {
    "selection": ActionLocation.CHANGE_LIST,
    "form": ActionLocation.CHANGE_FORM,
    "row": Location.ROW,
    "list": Location.LIST,
}


@dataclass(frozen=True)
class ActionOptions:
    icon: str = ""
    color: str = ""
    confirm: object = None
    form: type | None = None
    submit: str = ""
    link: Callable | None = None
    new_tab: bool = False

    @property
    def has_dialog(self):
        return bool(self.confirm or self.form)


NO_OPTIONS = ActionOptions()


class DialogForm(forms.Form):
    """For an action's form that needs ``self.request`` or ``self.queryset``."""

    def __init__(self, *args, request, queryset, **kwargs):
        self.request = request
        self.queryset = queryset
        super().__init__(*args, **kwargs)


def action(
    function=None,
    *,
    location="selection",
    icon="",
    color="",
    confirm=None,
    form=None,
    submit="",
    link=False,
    new_tab=False,
    permissions=None,
    description=None,
    description_plural=None,
):
    """
    Like ``admin.action``, for any ModelAdmin ("row" and "list" need unchained's).

    ``location`` is one or more of "selection", "form", "row" and "list". ``confirm`` is a
    question to ask first, or True. ``form`` is a form class to show first; the valid form is
    the function's fourth argument. ``submit`` is the text of the dialog's button.

    With ``link=True`` the function takes (self, request, obj) and returns a URL or None.
    For a list link obj is None. A link can open in a new tab with ``new_tab=True``.
    """
    names = [location] if isinstance(location, str | enum.Enum) else location
    try:
        locations = [name if isinstance(name, enum.Enum) else LOCATIONS[name] for name in names]
    except KeyError as error:
        raise ValueError(
            f"Unknown action location {error}. Use one of {', '.join(LOCATIONS)}."
        ) from None
    if link and ActionLocation.CHANGE_LIST in locations:
        raise ValueError("A link needs location='row', 'form' or 'list'.")
    if link and (form or confirm or submit):
        raise ValueError("A link cannot have a dialog.")
    if new_tab and not link:
        raise ValueError("Use new_tab=True with link=True.")

    def decorator(func):
        options = ActionOptions(icon, color, confirm, form, submit, func if link else None, new_tab)

        @wraps(func)
        def run(model_admin, request, queryset):
            if options.link:
                raise PermissionDenied  # A link is never a POST action.
            if _is_for_one_object(request) and not all(
                is_allowed(model_admin, request, run, obj) for obj in queryset
            ):
                raise PermissionDenied
            if not options.has_dialog:
                return func(model_admin, request, queryset)
            return _run_with_dialog(run, func, model_admin, request, queryset)

        run.unchained = options
        return admin.action(
            run,
            permissions=permissions,
            description=description,
            description_plural=description_plural,
            location=locations,
        )

    return decorator if function is None else decorator(function)


def field_name(location):
    """The name under which Django expects the chosen action."""
    return f"{location.value}-action"


def get_options(func):
    return getattr(func, "unchained", NO_OPTIONS)


def _is_for_one_object(request):
    return any(
        field_name(location) in request.POST
        for location in (Location.ROW, ActionLocation.CHANGE_FORM)
    )


def is_allowed(model_admin, request, func, obj):
    """
    The action's permissions for one object. Django calls ``has_<name>_permission(request)``
    without it, so methods that only take the request are fine too.
    """
    names = getattr(func, "allowed_permissions", None)
    if names is None:
        return True

    def check(name):
        method = getattr(model_admin, f"has_{name}_permission")
        try:
            signature(method).bind(request, obj)
        except TypeError:
            return method(request)
        return method(request, obj)

    return any(check(name) for name in names)


def get_actions(model_admin, request, location, obj=None):
    """Buttons and links available at this location, after checking permissions."""
    if "action_location" not in get_func_args(model_admin.get_actions):
        return []  # overridden with the signature from before Django 6.1
    names = model_format_dict(model_admin.opts)
    found = []
    for item in model_admin.get_actions(request, action_location=location).values():
        options = get_options(item.func)
        # Without unchained's decorator, nothing would check the object when the action runs.
        if obj is not None and options is not NO_OPTIONS:
            if not is_allowed(model_admin, request, item.func, obj):
                continue
        url = None
        # The changelist only checks if row actions exist. Build URLs when a menu opens.
        if options.link and (obj is not None or location is Location.LIST):
            url = options.link(model_admin, request, obj)
            if not url:
                continue
            url = str(url).strip()
            try:
                scheme = urlsplit(url).scheme
            except ValueError:
                continue
            if not url or scheme not in ("", "http", "https"):
                continue
        found.append(
            {
                "name": item.name,
                "label": item.description % names,
                "icon": options.icon,
                "color": options.color,
                "dialog": options.has_dialog,
                "url": url,
                "new_tab": options.new_tab,
            }
        )
    return found


def _run_with_dialog(run, func, model_admin, request, queryset):
    options = run.unchained
    step = request.headers.get(DIALOG_HEADER)
    confirmed = CONFIRM in request.POST
    form = None
    if options.form:
        kwargs = {"prefix": "dialog"}
        if issubclass(options.form, DialogForm):
            kwargs |= {"request": request, "queryset": queryset}
        data = (request.POST, request.FILES) if confirmed else ()
        form = options.form(*data, **kwargs)
    if confirmed and (form is None or form.is_valid()):
        if step == "validate":  # the script then submits the dialog like any other form
            return HttpResponse(status=204, headers={DIALOG_HEADER: "valid"})
        return func(model_admin, request, queryset, *([form] if form else []))

    opts = model_admin.opts
    one = _is_for_one_object(request)
    target = ""
    if field_name(Location.LIST) not in request.POST:
        count = 1 if one else queryset.count()
        if count == 1:
            target = str(queryset.first())
        else:
            target = f"{count} {opts.verbose_name_plural}"
    fallback = run.__name__.replace("_", " ").capitalize()
    title = getattr(run, "short_description", fallback)
    if not one:
        title = getattr(run, "plural_description", title)
    context = {
        "title": title % model_format_dict(opts),
        "message": "" if options.confirm is True else options.confirm,
        "target": target,
        "form": form,
        "submit": options.submit or _("Continue"),
        "color": options.color,
        "url": request.get_full_path(),
        # Whatever led here is sent again: the action, the selection, a custom action form.
        "hidden": [
            (name, value)
            for name, values in request.POST.lists()
            if name not in ("csrfmiddlewaretoken", CONFIRM)
            and not name.startswith(("form-", "dialog-"))  # list_editable, this dialog
            for value in values
        ],
        "confirm_name": CONFIRM,
    }
    if step:
        html = render_to_string("unchained/action_form.html", context, request)
        return HttpResponse(html, headers={DIALOG_HEADER: "form"})
    request.current_app = model_admin.admin_site.name
    context = {
        **model_admin.admin_site.each_context(request),
        **context,
        "opts": opts,
        "media": form.media if form else "",
    }
    return TemplateResponse(request, "unchained/action_page.html", context)


def declared_actions(model_admin):
    """(name, function) of the actions listed on the class."""
    for item in model_admin.actions or ():
        func = item if callable(item) else getattr(type(model_admin), item, None)
        if func:
            yield func.__name__ if callable(item) else item, func


def check_actions(model_admin):
    """Django checks the permissions of actions for a selection only."""
    errors = []
    for name, func in declared_actions(model_admin):
        locations = getattr(func, "locations", ())
        if not any(isinstance(location, Location) for location in locations):
            continue
        for permission in getattr(func, "allowed_permissions", ()):
            if not hasattr(model_admin, f"has_{permission}_permission"):
                errors.append(
                    checks.Error(
                        f"{type(model_admin).__name__} must define a "
                        f"has_{permission}_permission() method for the {name} action.",
                        obj=type(model_admin),
                        id="unchained.E007",
                    )
                )
    return errors
