"""
What Django 5.2 and 6.0 lack. Everything under ``if not NATIVE_ACTIONS`` can go once Django 6.1
is the oldest supported version, and the rest of this module can become plain imports.
"""

import enum

import django
from django.contrib import admin, messages
from django.contrib.admin.exceptions import DisallowedModelAdminToField
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.options import TO_FIELD_VAR
from django.contrib.admin.templatetags.base import InclusionAdminNode
from django.contrib.admin.utils import model_format_dict, unquote
from django.core.exceptions import BadRequest, PermissionDenied
from django.http import HttpResponseBase, HttpResponseRedirect
from django.utils.inspect import get_func_args
from django.utils.translation import gettext as _

# Django 6.1 added actions on the change form, and with them a location for every action.
NATIVE_ACTIONS = django.VERSION >= (6, 1)

if NATIVE_ACTIONS:
    from django.contrib.admin.options import ActionLocation
else:

    class ActionLocation(enum.Enum):
        CHANGE_FORM = "CHANGE_FORM"
        CHANGE_LIST = "CHANGE_LIST"


class Action(tuple):
    """The (function, name, description) of older versions, with the attributes of Django 6.1."""

    __slots__ = ()
    func = property(lambda self: self[0])
    name = property(lambda self: self[1])
    description = property(lambda self: self[2])


def takes_location(model_admin):
    """Whether get_actions() has the signature of Django 6.1, which UnchainedMixin has too."""
    return "action_location" in get_func_args(model_admin.get_actions)


def get_location_actions(model_admin, request, location):
    """{name: action} at one location, also for a get_actions() without ``action_location``."""
    if takes_location(model_admin):
        found = model_admin.get_actions(request, action_location=location)
    elif location is ActionLocation.CHANGE_LIST:
        found = model_admin.get_actions(request)
    else:
        return {}
    return {
        name: item if hasattr(item, "func") else Action(item[:3]) for name, item in found.items()
    }


def admin_action(function, *, permissions, description, description_plural, location):
    """``admin.action`` with the arguments of Django 6.1."""
    if NATIVE_ACTIONS:
        return admin.action(
            function,
            permissions=permissions,
            description=description,
            description_plural=description_plural,
            location=location,
        )
    function = admin.action(function, permissions=permissions, description=description)
    plural = description if description_plural is None else description_plural
    if plural is not None:
        function.plural_description = plural
    function.locations = location
    return function


def inclusion_node(name, *args, **kwargs):
    if NATIVE_ACTIONS:
        return InclusionAdminNode(name, *args, **kwargs)
    return InclusionAdminNode(*args, **kwargs)


class ActionLocationMixin:
    """Gives a ModelAdmin the action locations of Django 6.1, which already has them itself."""

    if not NATIVE_ACTIONS:

        def get_actions(self, request, action_location=ActionLocation.CHANGE_LIST):
            found = {}
            for name, (func, _name, text) in super().get_actions(request).items():
                if action_location in getattr(func, "locations", [ActionLocation.CHANGE_LIST]):
                    if action_location is ActionLocation.CHANGE_LIST:
                        text = getattr(func, "plural_description", text)
                    found[name] = Action((func, name, text))
            return found

        def _location_action_form(self, request, location, data=None):
            form = self.action_form(data, auto_id=None, prefix=location.value)
            names = model_format_dict(self.opts)
            form.fields["action"].choices = [
                ("", "---------"),
                *(
                    (action.name, action.description % names)
                    for action in get_location_actions(self, request, location).values()
                ),
            ]
            return form

        def response_action(self, request, queryset, action_location=ActionLocation.CHANGE_LIST):
            if action_location is ActionLocation.CHANGE_LIST:
                return super().response_action(request, queryset)
            form = self._location_action_form(request, action_location, request.POST)
            if not form.is_valid():
                self.message_user(request, _("No action selected."), messages.WARNING)
                return None
            across = form.cleaned_data["select_across"]
            if action_location is ActionLocation.CHANGE_FORM or not across:
                selected = request.POST.getlist(ACTION_CHECKBOX_NAME)
                if not selected:
                    return None
                queryset = queryset.filter(pk__in=selected)
            actions = get_location_actions(self, request, action_location)
            response = actions[form.cleaned_data["action"]].func(self, request, queryset)
            if isinstance(response, HttpResponseBase):
                return response
            return HttpResponseRedirect(request.get_full_path())

        def _changeform_view(self, request, object_id, form_url, extra_context):
            """Runs an action of the change form, instead of saving the form."""
            location = ActionLocation.CHANGE_FORM
            if (
                object_id
                and request.method == "POST"
                and f"{location.value}-action" in request.POST
                and not {"_save", "_saveasnew", "_continue", "_addanother"} & set(request.POST)
                and get_location_actions(self, request, location)
            ):
                to_field = request.POST.get(TO_FIELD_VAR, request.GET.get(TO_FIELD_VAR))
                if to_field and not self.to_field_allowed(request, to_field):
                    raise DisallowedModelAdminToField(f"The field {to_field} cannot be referenced.")
                obj = self.get_object(request, unquote(object_id), to_field)
                if not self.has_view_or_change_permission(request, obj):
                    raise PermissionDenied
                if obj is not None:
                    if request.POST.getlist(ACTION_CHECKBOX_NAME) != [str(obj.pk)]:
                        raise BadRequest
                    queryset = self.get_queryset(request)
                    response = self.response_action(request, queryset, action_location=location)
                    return response or HttpResponseRedirect(request.get_full_path())
            return super()._changeform_view(request, object_id, form_url, extra_context)

        def render_change_form(
            self, request, context, add=False, change=False, form_url="", obj=None
        ):
            location = ActionLocation.CHANGE_FORM
            if not add and get_location_actions(self, request, location):
                form = self._location_action_form(request, location)
                context |= {"action_form": form, "media": context["media"] + form.media}
            return super().render_change_form(
                request, context, add=add, change=change, form_url=form_url, obj=obj
            )
