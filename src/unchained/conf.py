import logging

from django.conf import settings
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger("unchained")

DEFAULTS = {
    # Shown in the top-left square: an icon name, an emoji or a letter.
    # Defaults to the first letter of AdminSite.site_header.
    "SITE_ICON": None,
    # Static path of an image to use instead of SITE_ICON.
    "SITE_LOGO": None,
    # Static path of the browser tab's icon.
    "SITE_FAVICON": None,
    # {"app_label.Model": "icon-name or emoji"}
    "ICONS": {},
    # Sidebar sections, see nav.py. None = Home + one section per app.
    "SIDEBAR": None,
    # Links in the menu under the site name, with the same options as the sidebar's items.
    "SITE_LINKS": [],
    # Menus that link the pages of several models, see page_menus.py.
    "PAGE_MENUS": [],
    # Static paths loaded on every admin page, after the theme's own files.
    "STYLES": [],
    "SCRIPTS": [],
    # Filters shown in a change list's toolbar; the rest are in the panel. None = all.
    "LIST_FILTER_VISIBLE": 5,
    # Themes offered in the user menu, in this order: {"name": ("Title", "icon-name or emoji")}.
    # The CSS of your own goes in STYLES, as [data-theme="name"] { ... }. "system" is light or
    # dark, like the user's device.
    "THEMES": {
        "system": (_("System theme"), "monitor"),
        "light": (_("Light theme"), "sun"),
        "gray": (_("Gray theme"), "sun-dim"),
        "dark": (_("Dark theme"), "moon"),
    },
    # The theme of users who haven't picked one. None = the first of THEMES.
    "THEME": None,
    # Records for the ⌘K search: a callable (or its dotted path) that takes the request and the
    # term, and returns [{"title", "link", "description", "icon"}].
    "SEARCH": None,
    # Ask before leaving a change form with unsaved changes.
    "WARN_UNSAVED": True,
}

BUILTIN_ICONS = {
    "auth.user": "user-round",
    "auth.group": "users-round",
    "sites.site": "globe",
}


# Ways to show page menus.
DISPLAYS = ("tabs", "dropdown")


def get(key):
    return getattr(settings, "UNCHAINED", {}).get(key, DEFAULTS[key])


def model_icon(model, model_admin=None):
    """ModelAdmin.icon, then UNCHAINED["ICONS"], then a generic fallback."""
    if name := getattr(model_admin, "icon", None):
        return name
    label = model._meta.label_lower
    for key, name in get("ICONS").items():
        if key.lower() == label:
            return name
    return BUILTIN_ICONS.get(label, "box")


def _label(value):
    """{"text", "color"} for "text" or ("text", "color"), or None if there is nothing to show."""
    text, color = value if isinstance(value, tuple | list) else (value, "")
    return {"text": text, "color": color} if text else None


def theme(request=None):
    """The user's pick if it is still offered, else the site's default."""
    themes = get("THEMES")
    picked = request.COOKIES.get("unchained_theme") if request else None
    return picked if picked in themes else get("THEME") or next(iter(themes), "system")


def load(source):
    return import_string(source) if isinstance(source, str) else source


def search(request, term):
    """What UNCHAINED["SEARCH"] finds for the ⌘K search."""
    source = get("SEARCH")
    return load(source)(request, term) or [] if source and term else []


def badge(source, request):
    """The label for a sidebar item's "badge": a callable or the dotted path of one."""
    try:
        return _label(load(source)(request))
    except Exception:
        # Decoration: one that fails shouldn't take the others with it.
        logger.exception("Could not get the sidebar badge from %r", source)
        return None
