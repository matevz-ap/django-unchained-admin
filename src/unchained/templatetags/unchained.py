import json
from decimal import Decimal

from django import template
from django.apps import apps
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.templatetags import admin_list
from django.contrib.admin.templatetags.admin_urls import add_preserved_filters
from django.contrib.admin.utils import display_for_value, quote
from django.template.defaultfilters import floatformat
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html
from django.utils.http import urlencode
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

from .. import actions, conditions, conf, filters, icons, list_views, nav, page_menus, panels, rows
from ..compat import NATIVE_ACTIONS, ActionLocation, inclusion_node

register = template.Library()

if not NATIVE_ACTIONS:

    @register.simple_tag
    def csp_nonce_attr(media=""):
        """Django 6.1 has this built in. The admin of older versions doesn't support nonces."""
        return media


@register.filter
def to_object_display_value(value):
    """The filter of Django 6.1's admin_filters, which older versions don't have."""
    return str(value).strip() or "-"


# Scripts ModelAdmin.media always includes. A read-only change list uses none of them.
DEFAULT_ADMIN_JS = {
    f"admin/js/{name}"
    for name in (
        "vendor/jquery/jquery.js",
        "vendor/jquery/jquery.min.js",
        "jquery.init.js",
        "core.js",
        "admin/RelatedObjectLookups.js",
        "actions.js",
        "urlify.js",
        "prepopulate.js",
        "vendor/xregexp/xregexp.js",
        "vendor/xregexp/xregexp.min.js",
    )
}


def _request(context):
    # Inclusion tags start a new context but keep the request on the object.
    return context.get("request") or getattr(context, "request", None)


def _used(context):
    return getattr(_request(context), "_unchained_icons", None)


@register.simple_tag(takes_context=True)
def shell(context):
    """Called first by base.html: page-level state, and starts collecting icons."""
    request = _request(context)
    result = {
        "favicon": conf.get("SITE_FAVICON"),
        "styles": conf.get("STYLES"),
        "scripts": conf.get("SCRIPTS"),
        "theme": conf.theme(request),
        "themes": [
            {"name": name, "title": title, "icon": icon}
            for name, (title, icon) in conf.get("THEMES").items()
        ],
    }
    if request is None:
        return result
    request._unchained_icons = {}
    result["sidebar_collapsed"] = request.COOKIES.get("unchained_sidebar") == "collapsed"
    headers = request.headers
    result["partial"] = (
        headers.get("HX-Request") == "true"
        and headers.get("HX-Target") == "main#main"
        and "HX-History-Restore-Request" not in headers
    )
    result["badges"] = headers.get("X-Unchained") == "badges" and context.get("has_permission")
    result["searching"] = headers.get("X-Unchained") == "search" and context.get("has_permission")
    result["search"] = bool(conf.get("SEARCH"))
    adminform, cl = context.get("adminform"), context.get("cl")
    if adminform or (cl and cl.formset):
        model_admin = (adminform or cl).model_admin
        result["warn_unsaved"] = getattr(model_admin, "warn_unsaved", conf.get("WARN_UNSAVED"))
    if adminform:
        result["before"] = getattr(model_admin, "change_form_before_template", None)
        result["after"] = getattr(model_admin, "change_form_after_template", None)
        if config := conditions.get_config(adminform, context.get("original")):
            result["conditions"] = json.dumps(config)
    return result


@register.simple_tag(takes_context=True)
def icon(context, name, css_class="", color=""):
    """{% icon "rocket" %} or {% icon "rocket" css_class="big" color="green" %}"""
    return icons.render(name, css_class=css_class, color=color, used=_used(context))


@register.simple_tag(takes_context=True)
def icon_sprite(context):
    """Shapes of every icon used so far on the page, each written once."""
    return icons.sprite(_used(context) or {})


@register.simple_tag(takes_context=True)
def app_model_icon(context, app_label, model_name):
    """
    Name of a model's icon. Takes labels rather than the class, because the template
    engine would call (instantiate) a class passed as an argument.
    """
    registry = nav.get_admin_site(_request(context))._registry
    try:
        model = apps.get_model(app_label, model_name)
    except LookupError:  # registered with a stand-in for a model, like that of django-constance
        label = f"{app_label}.{model_name}".lower()
        model = next(model for model in registry if model._meta.label_lower == label)
    return conf.model_icon(model, registry.get(model))


@register.simple_tag(takes_context=True)
def sidebar_sections(context):
    request = _request(context)
    builder = nav.Builder(request, context.get("available_apps") or [])
    sections = builder.build(conf.get("SIDEBAR"))
    request._unchained_unlisted = builder.unlisted(sections)
    return sections


@register.simple_tag(takes_context=True)
def site_links(context):
    """UNCHAINED["SITE_LINKS"], for the menu under the site name."""
    if not (specs := conf.get("SITE_LINKS")) or not (request := _request(context)):
        return []
    builder = nav.Builder(request, context.get("available_apps") or [])
    return [item for item in map(builder.item, specs) if item]


@register.simple_tag(takes_context=True)
def unlisted_models(context):
    """Models that the sidebar leaves out, for the ⌘K search. Known once the sidebar is built."""
    return getattr(_request(context), "_unchained_unlisted", [])


@register.simple_tag(takes_context=True)
def page_menu(context):
    """Called by base.html before the blocks that depend on it, see page_menus.py."""
    if not (request := _request(context)) or context.get("is_popup"):
        return {}
    obj = context.get("original") or context.get("object")
    opts = context.get("opts")
    if not hasattr(opts, "model"):
        opts = None  # a stand-in for a model's options, like that of django-constance
    if opts and not isinstance(obj, opts.model):
        obj = None
    return page_menus.get_menu(request, context.get("available_apps") or [], opts, obj)


@register.simple_tag(takes_context=True)
def clear_filters_url(context, cl):
    """The list without filters, or "" without any. The object the page menu is about stays."""
    if not (kept := page_menus.get_params(_request(context))):
        return cl.clear_all_filters_qs if cl.has_active_filters else ""
    names = {name for spec in cl.filter_specs for name in spec.expected_parameters()}
    names = {name for name in names if any(cl.filter_params.get(name, ()))} - set(kept)
    return cl.get_query_string(dict.fromkeys(names)) if names else ""


@register.simple_tag(takes_context=True)
def sidebar_badges(context):
    """{"url", "text", "color"} for each sidebar item that has something to show."""
    request = _request(context)
    found = []
    for section in sidebar_sections(context):
        for item in section["items"]:
            if item.get("badge") and (label := conf.badge(item["badge"], request)):
                found.append({"url": item["url"], **label})
    return found


@register.simple_tag(takes_context=True)
def search_results(context):
    """What the site's own search finds. Icons are inlined: the page's sprite may not have them."""
    request = _request(context)
    site = nav.get_admin_site(request)
    found = []
    for result in conf.search(request, request.GET.get("q", "").strip()):
        icon = result.get("icon") or "arrow-right"
        name, color = (icon, "") if isinstance(icon, str) else icon
        found.append(
            {
                "title": result["title"],
                "description": result.get("description", ""),
                "url": nav.resolve_link(result["link"], site.name),
                "icon": icons.render(name, color=color),
            }
        )
    return found


def _is_plain(action_form):
    """Whether choosing the action is all there is to an action form."""
    return set(action_form.fields) <= {"action", "select_across"}


@register.simple_tag(takes_context=True)
def topbar_actions(context):
    """Buttons for the actions of the whole list, or of the object on a change form."""
    request = _request(context)
    if request is None or context.get("is_popup"):
        return {}
    if cl := context.get("cl"):
        if not hasattr(cl.model_admin, "run_location_action"):
            return {}
        location = actions.Location.LIST
        found = actions.get_actions(cl.model_admin, request, location)
        hidden = [(f"{location.value}-select_across", 1)]
    else:
        adminform, action_form = context.get("adminform"), context.get("action_form")
        if not adminform or not action_form:
            return {}
        location, obj = ActionLocation.CHANGE_FORM, context["original"]
        hidden = [(ACTION_CHECKBOX_NAME, obj.pk)]
        if not _is_plain(action_form):
            # Django 6.1 shows it in the change form, with change_form_actions.html.
            return {} if NATIVE_ACTIONS else {"form": action_form, "hidden": hidden}
        found = actions.get_actions(adminform.model_admin, request, location, obj)
    # Two buttons and a menu for the rest, but no menu for a single one.
    visible = 3 if len(found) == 3 else 2
    return {
        "field": actions.field_name(location),
        "hidden": hidden,
        "buttons": found[:visible],
        "more": found[visible:],
    }


@register.simple_tag
def needs_action_form(action_form):
    """Whether a change form's action form has inputs of its own, so buttons can't replace it."""
    return not _is_plain(action_form)


@register.simple_tag(takes_context=True)
def dialog_actions(context, cl):
    """Names of the actions for a selection that open a dialog."""
    location = ActionLocation.CHANGE_LIST
    found = actions.get_actions(cl.model_admin, _request(context), location)
    return " ".join(item["name"] for item in found if item["dialog"])


@register.simple_tag(takes_context=True)
def site_brand(context):
    header = str(context.get("site_header") or "Django")
    return {
        "logo": conf.get("SITE_LOGO"),
        "icon": conf.get("SITE_ICON") or header[:1].upper(),
        "name": header,
    }


@register.simple_tag
def hx_list(cl):
    """
    Attributes that make plain links and GET forms swap #main in place.

    Left off where Django's own scripts bind to rows once at page load (popups,
    list_editable); those keep working as normal links.
    """
    if cl.is_popup or cl.formset:
        return ""
    return mark_safe(
        'hx-boost:inherited="true" hx-target:inherited="#main" '
        'hx-swap:inherited="outerHTML show:top showTarget:window"'
    )


def _js_path(js):
    return getattr(js, "_path", js)  # Media entries are strings or MediaAsset objects


@register.simple_tag
def list_js(cl, media):
    """
    ModelAdmin.media scripts for the change list, minus the ones it doesn't use.

    If the admin class adds scripts of its own they may rely on jQuery, so then only
    actions.js, which is replaced by unchained.js, is dropped. Filters may add files, too.
    """
    custom = [js for js in media._js if _js_path(js) not in DEFAULT_ADMIN_JS]
    needed = filters.get_media(cl)
    if custom or cl.is_popup or cl.formset:
        scripts = [js for js in media._js if _js_path(js) != "admin/js/actions.js"]
        needed = media.__class__(js=scripts) + needed
    return needed


@register.simple_tag(takes_context=True)
def render_filters(context, cl):
    """
    HTML of the filters in the toolbar and in the panel, and how many are in use.
    Each is rendered once, because that may run queries for its choices and counts.
    """
    html = {spec: admin_list.admin_list_filter(cl, spec) for spec in cl.filter_specs}
    # The object the page menu is about is in the top bar already.
    shown = page_menus.get_params(_request(context))
    toolbar, panel = filters.split_filters(cl, shown)
    return {
        "toolbar": [html[spec] for spec in toolbar],
        "panel": [html[spec] for spec in panel],
        "in_use": len(filters.filters_in_use(cl, shown)),
    }


@register.simple_tag(takes_context=True)
def list_view_links(context, cl):
    """``{"label", "url", "active"}`` of each of ModelAdmin.list_views."""
    request = _request(context)
    return list_views.get_links(cl, request, page_menus.get_params(request))


@register.simple_tag
def lazy_totals_url(cl):
    """Where to load the totals from after the page, or "" to include them."""
    if cl.is_popup or not getattr(cl.model_admin, "list_totals_lazy", False):
        return ""
    if not hasattr(cl, "get_totals_queryset"):
        return ""
    return cl.get_query_string()


@register.simple_tag(takes_context=True)
def list_totals(context, cl):
    """
    ``{"label", "value"}`` of each of ModelAdmin.list_totals. Queried here, so a template that
    leaves the totals out doesn't pay for them.
    """
    model_admin = cl.model_admin
    if cl.is_popup or not hasattr(model_admin, "get_list_totals"):
        return []
    if not hasattr(cl, "get_totals_queryset"):
        return []  # a plain ModelAdmin with a method of the same name, or its own ChangeList
    # Overriding only get_list_totals() is enough, so list_totals may be empty.
    request = _request(context)
    totals = model_admin.get_list_totals(request, cl.get_totals_queryset(request))

    def display(value):
        if isinstance(value, int | float | Decimal) and not isinstance(value, bool):
            return floatformat(value, "-2g")  # at most two decimals, averages have many
        return display_for_value(value, model_admin.get_empty_value_display())

    return [{"label": label, "value": display(value)} for label, value in totals.items()]


def _add_row_menus(context, cl, results, headers):
    """A last column with the button that opens a row's actions."""
    model_admin, request = cl.model_admin, _request(context)
    if cl.is_popup or not results or not hasattr(model_admin, "row_actions_view"):
        return
    if not actions.get_actions(model_admin, request, actions.Location.ROW):
        return
    before = '<td class="row-actions"><button type="button" class="icon-button" value="'
    # The CSS draws the icon, which keeps long lists small.
    after = (
        f'" aria-haspopup="true" aria-expanded="false" aria-label="{_("Actions")}"></button></td>'
    )
    for obj, row in zip(cl.result_list, results, strict=True):
        pk = quote(getattr(obj, cl.pk_attname))
        row.append(format_html("{}{}{}", mark_safe(before), pk, mark_safe(after)))
    headers.append(
        {
            "text": format_html('<span class="visually-hidden">{}</span>', _("Actions")),
            "sortable": False,
            "class_attrib": mark_safe(' class="row-actions"'),
        }
    )


@register.simple_tag
def row_actions_url(cl):
    """Where unchained.js gets a row's menu, or "" for admin classes without them."""
    if not hasattr(cl.model_admin, "row_actions_view"):
        return ""
    return reverse(
        f"admin:{cl.opts.app_label}_{cl.opts.model_name}_row_actions",
        args=(panels.PK_MARK,),
        current_app=cl.model_admin.admin_site.name,
    )


@register.simple_tag
def change_form_sheet_url(cl):
    """The URL of the forms that sheet.js opens from the list, or "" to leave their links alone."""
    # A plain ModelAdmin with the attribute doesn't have the view for it.
    supported = hasattr(cl.model_admin, "row_actions_view")
    if not supported or not cl.model_admin.change_form_sheet or cl.is_popup or cl.formset:
        return ""
    try:
        return reverse(
            f"admin:{cl.opts.app_label}_{cl.opts.model_name}_change",
            args=(panels.PK_MARK,),
            current_app=cl.model_admin.admin_site.name,
        )
    except NoReverseMatch:
        return ""


def result_list(context, cl):
    """Django's result_list context, with rows from rows.py and buttons for their panels."""
    headers = list(admin_list.result_headers(cl))
    results = rows.results(cl)
    _add_row_menus(context, cl, results, headers)
    columns = len(results[0]) if results else 0
    placeholders = panels.add_to_rows(cl, _request(context), results)
    if results and len(results[0]) > columns:
        label = format_html('<span class="visually-hidden">{}</span>', _("Details"))
        headers.insert(
            0, {"text": label, "sortable": False, "class_attrib": mark_safe(' class="row-toggle"')}
        )
    return {
        "cl": cl,
        "result_hidden_fields": list(admin_list.result_hidden_fields(cl)),
        "result_headers": headers,
        "num_sorted_fields": sum(1 for h in headers if h["sortable"] and h["sorted"]),
        "results": results,
        "panel_placeholders": placeholders,
    }


@register.tag(name="unchained_result_list")
def result_list_tag(parser, token):
    return inclusion_node(
        "unchained_result_list",
        parser,
        token,
        func=result_list,
        template_name="change_list_results.html",
        takes_context=True,
    )


def _rows_html(results):
    """The rows as one string, so the template doesn't loop over every cell."""
    if any(row.form for row in results):
        return ""  # may have errors to show
    return mark_safe(
        "".join(f"<tr>{''.join(row)}</tr>\n{getattr(row, 'panels', '')}" for row in results)
    )


@register.simple_tag(takes_context=True)
def result_groups(context, cl, results):
    """
    Rows split into groups for change_list_results.html. An ungrouped list is a single
    group without a label.
    """
    if not hasattr(cl, "get_groups"):
        return [{"rows": results, "html": _rows_html(results)}] if results else []

    field = cl.group_field
    group_icons = getattr(cl.model_admin, "list_group_icons", {})
    default = "circle"
    if related := field.related_model:
        registry = cl.model_admin.admin_site._registry
        default = conf.model_icon(related, registry.get(related))
    add_url = ""
    if not cl.is_popup and cl.model_admin.has_add_permission(_request(context)):
        opts = cl.opts
        try:
            add_url = reverse(
                f"admin:{opts.app_label}_{opts.model_name}_add",
                current_app=cl.model_admin.admin_site.name,
            )
        except NoReverseMatch:
            pass

    groups = cl.get_groups(results)
    for group in groups:
        value = group["value"]
        group["html"] = _rows_html(group["rows"])
        spec = group_icons.get(value, default)
        group["icon"], group["color"] = (spec, "") if isinstance(spec, str) else spec
        if add_url:
            query = urlencode({field.name: "" if value is None else value})
            group["add_url"] = add_preserved_filters(
                {"opts": cl.opts, "preserved_filters": cl.preserved_filters}, f"{add_url}?{query}"
            )
    return groups
