"""
Builds the sidebar from UNCHAINED["SIDEBAR"], which is a list of sections:

    [
        {"items": ["home", {"title": "Reports", "icon": "chart-line", "link": "reports"}]},
        {"title": "Work", "items": ["tasks.Issue", "tasks.Project"]},
        "auth",   # every model of one app
        "*",      # every app not mentioned elsewhere
    ]

Everything is driven by the app list Django already computed for the request, so model
permissions are respected and no extra queries are made. Badges are the exception, so the
sidebar only has a place for them; unchained.js fetches them once the page is shown.
"""

from urllib.parse import unquote

from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext as _

from . import conf


def get_admin_site(request):
    from django.contrib.admin import site

    match = getattr(request, "resolver_match", None)
    func = getattr(match, "func", None)
    if found := getattr(func, "admin_site", None):
        return found
    return getattr(getattr(func, "model_admin", None), "admin_site", site)


def resolve_link(link, current_app):
    link = str(link)
    if link.startswith(("/", "#", "http://", "https://")):
        return link
    try:
        return reverse(link, current_app=current_app)
    except NoReverseMatch:
        return reverse(f"admin:{link}", current_app=current_app)


class Builder:
    def __init__(self, request, app_list):
        self.request = request
        self.site = get_admin_site(request)
        self.apps = {app["app_label"]: app for app in app_list}
        self.models = {
            f"{label}.{model['object_name']}".lower(): model
            for label, app in self.apps.items()
            for model in app["models"]
        }
        self.placed = set()

    def home(self):
        return {
            "title": _("Home"),
            "icon": "house",
            "url": reverse("admin:index", current_app=self.site.name),
        }

    def model(self, key, **overrides):
        model = self.models.get(key.lower())
        self.placed.add(key.lower())
        if not model or not model["admin_url"]:
            return None  # not registered, or the user may not view it
        model_admin = self.site._registry.get(model["model"])
        return {
            "title": model["name"],
            "icon": conf.model_icon(model["model"], model_admin),
            "url": model["admin_url"],
            "search": bool(getattr(model_admin, "search_fields", None)),
            "badge": getattr(model_admin, "sidebar_badge", None),
            **overrides,
        }

    def item(self, spec):
        if spec == "home":
            return self.home()
        if isinstance(spec, str):
            return self.model(spec)
        spec = dict(spec)
        permission = spec.pop("permission", None)
        if callable(permission):
            if not permission(self.request):
                return None
        elif permission and not self.request.user.has_perm(permission):
            return None
        if key := spec.pop("model", None):
            return self.model(key, **spec)
        return {**spec, "url": resolve_link(spec["link"], self.site.name)}

    def app(self, label):
        app = self.apps.get(label)
        if not app:
            return None
        keys = [f"{label}.{m['object_name']}" for m in app["models"]]
        return {"title": app["name"], "items": keys}

    def build(self, config):
        if config is None:
            config = [{"items": ["home"]}, "*"]
        sections = []
        for spec in config:
            if spec == "*":
                sections.append("*")
                continue
            if isinstance(spec, str):
                spec = self.app(spec)
            if spec:
                items = [i for i in map(self.item, spec["items"]) if i]
                sections.append({"title": spec.get("title"), "items": items})
        if "*" in sections:
            rest = []
            for label in self.apps:
                section = self.app(label)
                keys = [k for k in section["items"] if k.lower() not in self.placed]
                rest.append({**section, "items": [i for i in map(self.model, keys) if i]})
            at = sections.index("*")
            sections[at : at + 1] = rest
        sections = [s for s in sections if s != "*" and s["items"]]
        for item in (item for section in sections for item in section["items"]):
            item["has_badge"] = bool(item.get("badge"))  # templates would call the badge itself
        # The titles of the sections the user closed, written by unchained.js.
        closed = self.request.COOKIES.get("unchained_closed_sections", "").split("&")
        closed = {unquote(title) for title in closed}
        for section in sections:
            section["closed"] = bool(section["title"]) and str(section["title"]) in closed
        self.mark_active(sections)
        return sections

    def unlisted(self, sections):
        """Items of the models the user may view that have no link in the sidebar."""
        listed = {item["url"] for section in sections for item in section["items"]}
        items = [item for item in map(self.model, self.models) if item]
        return [item for item in items if item["url"] not in listed]

    def mark_active(self, sections):
        """The current page is the item with the longest URL that prefixes the path."""
        items = [i for s in sections for i in s["items"]]
        home = reverse("admin:index", current_app=self.site.name)
        path = self.request.path
        matches = [
            i for i in items if path == i["url"] or (i["url"] != home and path.startswith(i["url"]))
        ]
        if matches:
            max(matches, key=lambda i: len(i["url"]))["active"] = True
