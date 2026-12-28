"""
``ModelAdmin.conditional_fields``: fields of a change form that are only shown while other
fields have certain values.

    conditional_fields = {
        "address": {"ships": True},                  # checked, or not empty
        "reason": {"status": ["held", "rejected"]},  # one of these
    }

form.js shows and hides them. Fields are still submitted and validated when hidden, so
a field that is shown on a condition should not be required.
"""

from django.contrib.admin.utils import flatten_fieldsets
from django.core import checks
from django.core.exceptions import FieldDoesNotExist


def _plain(value):
    """A value as it appears in the form. True and False mean having any value or none."""
    if value is None or isinstance(value, bool):
        return bool(value)
    return str(getattr(value, "value", value))


def get_config(adminform, obj):
    """
    What form.js needs, or None: the conditions, and the values of fields they refer to
    that aren't inputs because they are read-only.
    """
    conditions = getattr(adminform.model_admin, "conditional_fields", None)
    if not conditions:
        return None
    fields, values = {}, {}
    for name, needed in conditions.items():
        fields[name] = {
            other: [
                _plain(v) for v in (value if isinstance(value, list | tuple | set) else [value])
            ]
            for other, value in needed.items()
        }
        for other in needed:
            if other not in adminform.form.fields:
                values[other] = _current_value(obj, other)
    return {"fields": fields, "values": values}


def _current_value(obj, name):
    """The values of a read-only field, like those of an input: "on" for a checked box."""
    if obj is None:
        return []
    try:
        field = obj._meta.get_field(name)
    except FieldDoesNotExist:
        return []
    if field.many_to_many:
        return [str(item.pk) for item in getattr(obj, field.name).all()]
    value = field.value_from_object(obj)
    if isinstance(value, bool):
        return ["on"] if value else []
    return [] if value in (None, "") else [str(value)]


def check_conditional_fields(model_admin):
    conditions = model_admin.conditional_fields
    cls = type(model_admin)
    if not isinstance(conditions, dict) or not all(
        isinstance(needed, dict) for needed in conditions.values()
    ):
        return [
            checks.Error(
                "The value of 'conditional_fields' must be a dictionary of dictionaries.",
                hint='For example {"address": {"ships": True}}.',
                obj=cls,
                id="unchained.E008",
            )
        ]
    known = {field.name for field in model_admin.opts.get_fields()}
    known |= set(getattr(model_admin.form, "declared_fields", ()))
    known |= set(model_admin.readonly_fields)
    known |= set(flatten_fieldsets(model_admin.fieldsets or ()))
    names = [*conditions, *(other for needed in conditions.values() for other in needed)]
    return [
        checks.Error(
            f"The value of 'conditional_fields' refers to '{name}', which is not a field of "
            f"the form.",
            obj=cls,
            id="unchained.E008",
        )
        for name in dict.fromkeys(names)
        if name not in known
    ]
