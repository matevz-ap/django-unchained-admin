"""
Links between related pages, as tabs or as a dropdown in the title, from UNCHAINED["PAGE_MENUS"],
a list of groups:

    [
        {"items": ["auth.User", "auth.Group"], "display": "dropdown"},
        {
            "object": "shop.Customer",
            "items": [
                "shop.Customer",
                {"model": "shop.Order", "field": "customer"},
                {"title": "Report", "icon": "chart-line", "link": lambda request, pk: ...},
            ],
        },
        "shop.menus.get_menu",
    ]

The first kind links lists, and is shown on those. The second is about one object: its items lead
to its form and to lists that are filtered by it. That filter, in the URL, is what tells which
object it is; Django already keeps it in the links from a list to its forms and back.

The third is a function, or the path of one, for menus that depend on more than that. It takes the
request, the model's options and the object, and returns a group of links for the page or None.
"""

from django.apps import apps
from django.contrib.admin.utils import get_fields_from_path, quote
from django.core import checks
from django.core.exceptions import FieldDoesNotExist
from django.http import QueryDict
from django.urls import reverse
from django.utils.http import urlencode

from . import conf, nav

PRESERVED_FILTERS = "_changelist_filters"


def _groups():
    return [group for group in conf.get("PAGE_MENUS") if isinstance(group, dict)]


def _model_of(item):
    """The lowercase label of an item's model, or "" for a link."""
    label = item if isinstance(item, str) else item.get("model", "")
    return label.lower()


def _own_item(group):
    """The item that leads to the group's object itself, or None."""
    own = group["object"].lower()
    items = (i for i in group["items"] if _model_of(i) == own)
    return next((i for i in items if isinstance(i, str) or "field" not in i), None)


def _parameter(item):
    """The query string parameter that filters by the object, the same as in Django's filters."""
    field = get_fields_from_path(apps.get_model(item["model"]), item["field"])[-1]
    return f"{item['field']}__{field.target_field.name}__exact"


def find_scope(request, opts):
    """(group, item, pk) of the object that the current list, or a form opened from it, is about."""
    params = request.GET
    if PRESERVED_FILTERS in params:
        params = QueryDict(params[PRESERVED_FILTERS])
    for group in _groups():
        for item in group["items"] if "object" in group else ():
            if _model_of(item) != opts.label_lower or "field" not in item:
                continue
            values = params.getlist(_parameter(item))
            if len(values) == 1 and values[0]:
                return group, item, values[0]
    return None


def get_initial(request, opts):
    """Form data for adding an object from a list that is filtered by another one."""
    if not (scope := find_scope(request, opts)):
        return {}
    _group, item, pk = scope
    if "__" in item["field"]:
        return {}
    field = opts.get_field(item["field"])
    if not field.concrete:
        return {}
    return {field.name: [pk] if field.many_to_many else pk}


class _Builder(nav.Builder):
    def object_item(self, spec, obj):
        """The item of a group about ``obj``."""
        spec = {"model": spec} if isinstance(spec, str) else dict(spec)
        field = spec.pop("field", None)
        if callable(spec.get("link")):
            spec["link"] = spec["link"](self.request, obj.pk)
        item = self.item(spec)
        if item is None or "model" not in spec:
            return item
        if field:
            query = urlencode({_parameter({**spec, "field": field}): obj.pk})
            return {**item, "url": f"{item['url']}?{query}"}
        opts = obj._meta
        url = reverse(
            f"admin:{opts.app_label}_{opts.model_name}_change",
            args=(quote(obj.pk),),
            current_app=self.site.name,
        )
        return {**item, "title": spec.get("title", opts.verbose_name), "url": url}


def _object_result(builder, group, current, obj):
    items = []
    for spec in group["items"]:
        if item := builder.object_item(spec, obj):
            items.append({**item, "active": spec is current})
    own = builder.object_item(_own_item(group), obj)
    title = next((item["title"] for item in items if item["active"]), "")
    return {
        "items": items,
        "display": group.get("display", "tabs"),
        # The object's own pages are titled by its name, which isn't repeated before it then.
        "title": obj if current is _own_item(group) else title,
        "object": None if current is _own_item(group) else obj,
        "object_url": own["url"] if own else "",
        "list": builder.model(group["object"]),
        "params": {},
    }


def _function_result(builder, source, opts, obj):
    """The menu of a function, which decides where it is shown."""
    if not (group := conf.load(source)(builder.request, opts, obj)):
        return None
    items = [item for item in map(builder.item, group["items"]) if item]
    for item in items:
        item.setdefault("active", item["url"].partition("?")[0] == builder.request.path)
    current = next((item for item in items if item["active"]), {})
    return {
        "items": items,
        "display": group.get("display", "tabs"),
        "title": current.get("title") or (opts.verbose_name_plural if opts else ""),
        "icon": current.get("icon"),
        "params": {},
    }


def build(request, app_list, opts, obj):
    """
    ``{"items", "display", "title", "object", "object_url", "list", "params"}``: the object that
    the page is about, if it isn't the object's own, the sidebar item of its model's list, and the
    parameters that keep a list about the object.
    """
    result = {"items": [], "params": {}}
    if not (config := conf.get("PAGE_MENUS")):
        return result
    builder = _Builder(request, app_list)
    for source in config:
        if not isinstance(source, dict) and (found := _function_result(builder, source, opts, obj)):
            return found
    groups = _groups()
    if opts and obj is not None:
        for group in groups:
            if group.get("object", "").lower() == opts.label_lower:
                return _object_result(builder, group, _own_item(group), obj)
    if opts and (scope := find_scope(request, opts)):
        group, current, pk = scope
        model_admin = builder.site._registry.get(apps.get_model(group["object"]))
        found = model_admin and model_admin.get_object(request, pk)
        if found and model_admin.has_view_or_change_permission(request, found):
            params = {_parameter(current): [str(found.pk)]}
            return {**_object_result(builder, group, current, found), "params": params}
    for group in groups:
        if "object" in group:
            continue
        items = [item for item in map(builder.item, group["items"]) if item]
        if current := next((item for item in items if item["url"] == request.path), None):
            current["active"] = True
            return {
                **result,
                "items": items,
                "display": group.get("display", "tabs"),
                "title": current["title"],
                "icon": current.get("icon"),
            }
    return result


def get_menu(request, app_list, opts, obj):
    """``build()``, remembered for the rest of the page."""
    menu = build(request, app_list, opts, obj)
    if len(menu["items"]) > 1:
        menu["as_tabs"] = menu["display"] == "tabs"
        menu["as_dropdown"] = not menu["as_tabs"]
    request._unchained_page_menu = menu
    return menu


def get_params(request):
    return getattr(request, "_unchained_page_menu", {}).get("params", {})


def _item_problem(group, item):
    if not isinstance(item, str | dict):
        return f"has the item {item!r}, which is not a model or a dictionary."
    label = _model_of(item)
    if not label:
        return None if "link" in item else f"has the item {item!r} without a 'model' or 'link'."
    try:
        model = apps.get_model(label)
    except (LookupError, ValueError):
        return f"refers to '{label}', which is not a model."
    if "object" not in group:
        return None
    if isinstance(item, str) or "field" not in item:
        if label != group["object"].lower():
            return f"needs a 'field' for '{label}', which points to '{group['object']}'."
        return None
    try:
        field = get_fields_from_path(model, item["field"])[-1]
        related = field.related_model
    except (FieldDoesNotExist, AttributeError):
        return f"refers to '{item['field']}', which is not a field of '{label}'."
    if related is None or related._meta.label_lower != group["object"].lower():
        return f"has the field '{item['field']}', which doesn't point to '{group['object']}'."
    if not field.target_field.primary_key:
        return f"has the field '{item['field']}', which doesn't point to a primary key."
    return None


def check_page_menus():
    """What is wrong with UNCHAINED["PAGE_MENUS"]."""
    problems = []
    for group in conf.get("PAGE_MENUS"):
        if isinstance(group, str) or callable(group):
            try:
                valid = callable(conf.load(group))
            except ImportError:
                valid = False
            if not valid:
                problems.append(f"refers to '{group}', which is not a function.")
            continue
        if not isinstance(group, dict) or not isinstance(group.get("items"), list | tuple):
            problems.append(f"has the group {group!r}, which is not a dictionary with 'items'.")
            continue
        found = [problem for item in group["items"] if (problem := _item_problem(group, item))]
        if (display := group.get("display", "tabs")) not in conf.DISPLAYS:
            found.append(f"has the display {display!r}, which is not 'tabs' or 'dropdown'.")
        if not found and "object" in group and _own_item(group) is None:
            found.append(f"needs '{group['object']}' as one of its items.")
        problems += found
    return [checks.Error(f"UNCHAINED['PAGE_MENUS'] {p}", id="unchained.E010") for p in problems]
