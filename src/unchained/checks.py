import re
from difflib import get_close_matches

from django.contrib import admin
from django.core.checks import Error, Warning, register

from . import conf, icons, page_menus
from .actions import Location, declared_actions, get_options
from .compat import NATIVE_ACTIONS, ActionLocation, takes_location


def _is_theme(value):
    return isinstance(value, tuple | list) and len(value) == 2


def _configured_icons():
    yield "SITE_ICON", conf.get("SITE_ICON")
    for key, name in conf.get("ICONS").items():
        yield f"ICONS[{key!r}]", name
    for key, value in conf.get("THEMES").items():
        if _is_theme(value):
            yield f"THEMES[{key!r}]", value[1]
    for section in conf.get("SIDEBAR") or ():
        if isinstance(section, dict):
            for item in section["items"]:
                if isinstance(item, dict):
                    yield (
                        f"SIDEBAR item {str(item.get('title') or item.get('model'))!r}",
                        item.get("icon"),
                    )
    for item in conf.get("SITE_LINKS"):
        if isinstance(item, dict):
            yield (
                f"SITE_LINKS item {str(item.get('title') or item.get('model'))!r}",
                item.get("icon"),
            )
    for group in conf.get("PAGE_MENUS"):
        for item in group["items"] if isinstance(group, dict) and "items" in group else ():
            if isinstance(item, dict):
                yield (
                    f"PAGE_MENUS item {str(item.get('title') or item.get('model'))!r}",
                    item.get("icon"),
                )
    for model_admin in admin.site._registry.values():
        yield f"{type(model_admin).__name__}.icon", getattr(model_admin, "icon", None)
        for value in getattr(model_admin, "list_group_icons", {}).values():
            name = value if isinstance(value, str) else value[0]
            yield f"{type(model_admin).__name__}.list_group_icons", name
        for name, func in declared_actions(model_admin):
            yield f"the action {type(model_admin).__name__}.{name}", get_options(func).icon


@register()
def check_icons(app_configs, **kwargs):
    found = []
    for where, name in _configured_icons():
        if name and icons.SLUG.fullmatch(name) and icons.find(name) is None:
            close = get_close_matches(name, icons.lucide(), n=3)
            found.append(
                Warning(
                    f"Unknown icon {name!r} in {where}.",
                    hint=(f"Did you mean {', '.join(close)}? " if close else "")
                    + f"Or add templates/unchained/icons/{name}.svg.",
                    id="unchained.W001",
                )
            )
    return found


@register()
def check_page_menus(app_configs, **kwargs):
    return page_menus.check_page_menus()


@register()
def check_themes(app_configs, **kwargs):
    themes = conf.get("THEMES")
    found = []
    for name, value in themes.items():
        if not re.fullmatch(r"[\w-]+", name, re.ASCII):  # it is stored in a cookie
            found.append(
                Error(
                    f"The name {name!r} in UNCHAINED['THEMES'] may only have letters, digits, "
                    "hyphens and underscores.",
                    id="unchained.E020",
                )
            )
        if not _is_theme(value):
            found.append(
                Error(
                    f"UNCHAINED['THEMES'][{name!r}] must be a title and an icon.",
                    hint='For example: ("Sepia", "coffee").',
                    id="unchained.E021",
                )
            )
    default = conf.get("THEME")
    if default and default not in themes:
        found.append(
            Error(
                f"UNCHAINED['THEME'] is {default!r}, which isn't in UNCHAINED['THEMES'].",
                hint=f"Use one of: {', '.join(themes)}.",
                id="unchained.E022",
            )
        )
    return found


@register()
def check_search(app_configs, **kwargs):
    source = conf.get("SEARCH")
    try:
        valid = source is None or callable(conf.load(source))
    except ImportError:
        valid = False
    if valid:
        return []
    return [
        Error(
            f"UNCHAINED['SEARCH'] is {source!r}, which isn't a function or the path of one.",
            hint='For example: "shop.admin.search", which takes the request and the term.',
            id="unchained.E023",
        )
    ]


@register()
def check_app_order(app_configs, **kwargs):
    from django.apps import apps

    names = [config.name for config in apps.get_app_configs()]
    if "django.contrib.admin" in names and names.index("unchained") > names.index(
        "django.contrib.admin"
    ):
        return [
            Warning(
                "'unchained' must come before 'django.contrib.admin' in INSTALLED_APPS.",
                hint="Otherwise Django's own admin templates are used and the theme has no effect.",
                id="unchained.W002",
            )
        ]
    return []


@register()
def check_action_locations(app_configs, **kwargs):
    warnings = []
    for model_admin in admin.site._registry.values():
        name = type(model_admin).__name__
        supported = hasattr(model_admin, "run_location_action")
        if supported and takes_location(model_admin):
            continue
        for action, func in declared_actions(model_admin):
            locations = getattr(func, "locations", ())
            if supported:
                if any(location is not ActionLocation.CHANGE_LIST for location in locations):
                    warnings.append(
                        Warning(
                            f"The action '{action}' is only shown for selected rows, because "
                            f"{name}.get_actions() doesn't take an action_location.",
                            hint="Add action_location=ActionLocation.CHANGE_LIST to its "
                            "arguments and pass it on to super(). ActionLocation is in "
                            "unchained.admin.",
                            obj=type(model_admin),
                            id="unchained.W004",
                        )
                    )
            elif any(
                isinstance(location, Location)
                or (location is ActionLocation.CHANGE_FORM and not NATIVE_ACTIONS)
                for location in locations
            ):
                warnings.append(
                    Warning(
                        f"The action '{action}' is for a location that {name} doesn't support.",
                        hint="Use unchained.admin.ModelAdmin or UnchainedMixin.",
                        obj=type(model_admin),
                        id="unchained.W003",
                    )
                )
    return warnings
