"""
Saved views: named links above a change list, for ``ModelAdmin.list_views``. A view is only a
query string, so it needs no queries or tables, and its filters show in the toolbar.
"""

from django.contrib.admin.views.main import ORDER_VAR
from django.core import checks
from django.utils.http import urlencode
from django.utils.translation import gettext as _


def _to_text(value):
    # Django's boolean filter only recognizes 1 and 0.
    return str(int(value) if isinstance(value, bool) else value)


def _to_params(view):
    """The view as in ``ChangeList.filter_params``: {name: [text, ...]}"""
    return {
        name: [_to_text(v) for v in (value if isinstance(value, list | tuple | set) else [value])]
        for name, value in view.items()
    }


def _match(params, current):
    """
    How well a view fits the list, or None if it doesn't. Filters on top of the view's own are
    fine, and so is another order, unless the order is all there is to the view.
    """
    filters = {name: set(values) for name, values in params.items() if name != ORDER_VAR}
    if any(set(current.get(name, ())) != values for name, values in filters.items()):
        return None
    same_order = params.get(ORDER_VAR) == current.get(ORDER_VAR)
    if not filters and params and not same_order:
        return None
    return len(filters), ORDER_VAR in params and same_order


def get_links(cl, request, base):
    """``{"label", "url", "active"}`` for "All" and each view, or [] without views.
    ``base`` has the parameters every link keeps."""
    get_list_views = getattr(cl.model_admin, "get_list_views", None)
    if cl.is_popup or get_list_views is None:
        return []
    views = []
    for label, view in get_list_views(request).items():
        if callable(view):
            view = view(request)
        if view is not None:
            views.append((label, _to_params(view)))
    if not views:
        return []
    views.insert(0, (_("All"), {}))
    matches = [_match(params, cl.filter_params) for _label, params in views]
    active = matches.index(max(match for match in matches if match is not None))
    return [
        {
            "label": label,
            "url": f"?{urlencode({**base, **params}, doseq=True)}",
            "active": i == active,
        }
        for i, (label, params) in enumerate(views)
    ]


def check_list_views(model_admin):
    views = model_admin.list_views
    if isinstance(views, dict) and all(isinstance(v, dict) or callable(v) for v in views.values()):
        return []
    return [
        checks.Error(
            "The value of 'list_views' must be a dictionary of labels and views. A view is a "
            "dictionary of query string parameters, or a callable that returns one.",
            hint='For example {"Urgent": {"priority__exact": 4}}.',
            obj=type(model_admin),
            id="unchained.E009",
        )
    ]
