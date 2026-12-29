# Reference

Everything here is optional. See the [README](../README.md) for installing the theme.

- [Grouped lists](#grouped-lists)
- [Totals](#totals)
- [Your own content around lists and forms](#your-own-content-around-lists-and-forms)
- [Custom columns](#custom-columns)
- [Actions](#actions)
- [Change forms](#change-forms)
- [Row panels](#row-panels)
- [Autocompletes](#autocompletes)
- [Filters](#filters)
- [Saved views](#saved-views)
- [Page menus](#page-menus)
- [Fewer queries](#fewer-queries)
- [Icons](#icons)
- [Settings](#settings)
- [Styling](#styling)

## Grouped lists

Use `unchained.admin.ModelAdmin` (or `UnchainedMixin`) for lists grouped like a task tracker:

```python
from unchained.admin import ModelAdmin


@admin.register(Issue)
class IssueAdmin(ModelAdmin):
    icon = "circle-dot"
    list_group_by = "status"  # choices, foreign key, boolean or any column
    list_group_icons = {
        "todo": ("status-todo", "gray"),
        "done": ("status-done", "green"),
    }
```

Groups follow the order of the field's choices, or the related model's `Meta.ordering`. Colors:
`gray red orange yellow green blue purple pink`. On large tables, index the group field:
with choices, the rows of a page are then read through that index. Counting the groups still covers
every matching row, unless you [turn counts off](#large-tables).

## Totals

Show totals above a list, next to any [saved views](#saved-views). They cover all pages and follow the filters and search:

```python
from django.db.models import Avg, Count, Q, Sum


@admin.register(Order)
class OrderAdmin(ModelAdmin):
    list_totals = {
        "Revenue": Sum("amount"),
        "Average": Avg("amount"),
        "Unpaid": Count("pk", filter=Q(paid=False)),
    }
```

All totals are one extra query, but on every visit, and without filters it reads the whole table.

To show the list first and load slow totals after it, set `list_totals_lazy = True`. Until then,
the labels of `list_totals` are shown without values.

If `get_queryset()` has slow annotations that the totals don't need, give the totals a queryset of
their own. The list's filters and search are applied to it:

```python
    def get_list_totals_queryset(self, request):
        return Order.objects.all()
```

It replaces `get_queryset()`, so repeat any limits on what the user may see, and keep annotations
that your filters, search or totals use.

To format values, or add ones from elsewhere, extend `get_list_totals`. Its `queryset` is already
filtered:

```python
    def get_list_totals(self, request, queryset):
        totals = super().get_list_totals(request, queryset)
        totals["Revenue"] = f"€{totals['Revenue'] or 0:,.2f}"
        return totals
```

To change the HTML, override `unchained/totals.html`. For one model, override the `totals` block in
`admin/<app>/<model>/change_list.html`:

```django
{% extends "admin/change_list.html" %}
{% block totals %}{{ block.super }}<p>Anything else</p>{% endblock %}
```

## Your own content around lists and forms

Name a template to add anything above a list, or above and below a change form, such as a warning,
shortcuts or related records. This works with any admin class:

```python
class CustomerAdmin(admin.ModelAdmin):
    list_before_template = "shop/customer_list_before.html"
    change_form_before_template = "shop/customer_before.html"
    change_form_after_template = "shop/customer_after.html"
```

They get the same context as the page: `cl` in lists, `original` in forms (missing when adding), and
what you pass as `extra_context` to `changelist_view()` or `change_view()`. The list's template is
rendered again when you filter or search, and left out of popups. Those of forms are outside the `<form>`,
and are shown in popups and [sheets](#in-a-sheet), too; check `is_popup` to leave something out.

## Custom columns

Write columns as in any Django admin, with `@admin.display` and `format_html`. Two CSS classes cover
the common cases: `subtext` is a muted second line, and `badge` is a pill.

```python
from django.utils.html import format_html


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["order", "state"]
    list_select_related = ["customer"]

    @admin.display(description="Order", ordering="number")
    def order(self, obj):
        return format_html('{}<span class="subtext">{}</span>', obj.number, obj.customer)

    @admin.display(description="Status", ordering="status")
    def state(self, obj):
        color = "green" if obj.status == "paid" else "orange"
        return format_html(
            '<span class="badge" data-color="{}">{}</span>', color, obj.get_status_display()
        )
```

`data-color` takes the [group colors](#grouped-lists); without it, a badge is gray. For anything else,
add your own classes in a stylesheet listed in `STYLES`.

### Fields that save themselves

The theme includes [htmx](https://htmx.org), so a column can show a field that saves when it changes:

```python
    @admin.display(description="Rating")
    def rating(self, obj):
        return format_html(
            '<input type="number" name="rating" value="{}" hx-post="{}" hx-swap="none">',
            obj.rating,
            reverse("order_rating", args=[obj.pk]),
        )
```

The request has the field's own value, its `hx-vals` and the fields in its `hx-include`. The other rows
and the selection are left out, unlike in other forms, where htmx sends every field. To send them all,
add `hx-include="closest form"`.

For the same in a form of your own, add `data-own-values` to the `<form>`.

Two attributes handle the answer. They work on any page of the admin:

- `data-revert` on a field shows a green border once it is saved. If saving fails, a message is shown
  and a select or checkbox goes back to the saved choice. A text stays, and the field has
  `data-unsaved` until it is saved.
- `data-remove-row` on a field or button removes its row from the list, for example after approving it.

```python
        return format_html(
            '<button type="button" class="button" hx-post="{}" hx-swap="none" data-remove-row>Approve</button>',
            reverse("order_approve", args=[obj.pk]),
        )
```

To say what went wrong, answer with a plain text and the status 400, 409 or 422. A redirect counts as
a failure, because that is how an expired session answers.

## Actions

`unchained.admin.action` is Django's `@admin.action` with more places to show an action in, an icon,
a color and a dialog:

```python
from unchained.admin import DialogForm, ModelAdmin, action


class RejectForm(DialogForm):  # or any form; this one has self.request and self.queryset
    reason = forms.CharField()


@admin.register(Order)
class OrderAdmin(ModelAdmin):
    actions = ["ship", "reject", "sync"]

    @action(description="Ship", location=["row", "form"], icon="truck", permissions=["ship"])
    def ship(self, request, queryset):
        queryset.update(status="shipped")

    def has_ship_permission(self, request, obj=None):
        return obj is None or obj.status == "paid"

    @action(description="Reject…", location=["row", "selection"], color="red", form=RejectForm)
    def reject(self, request, queryset, form):
        queryset.update(status="rejected", reason=form.cleaned_data["reason"])

    @action(description="Sync now", location="list", confirm="This takes a few minutes.")
    def sync(self, request, queryset): ...
```

| `location` | Where | `queryset` |
|---|---|---|
| `"selection"` (default) | The bar for selected rows | The selected rows |
| `"row"` | A menu at the end of each row | That row |
| `"form"` | Buttons at the top of the change form | That object |
| `"list"` | Buttons at the top of the list | All pages of the list, as filtered |

- `confirm` is a question to ask first, or `True` for only a title and buttons. `form` shows a form,
  and passes it to the action once it's valid. `submit` is the text of the dialog's button.
- For a row or a form, `has_<name>_permission()` also gets the object, if it takes one. It is checked
  for the menu and again when the action runs.
- `"row"` and `"list"` need `unchained.admin.ModelAdmin`; the rest works with any. Django's own
  actions for the change form are shown as buttons, too.
- An action on the change form doesn't save the form first.
- Before Django 6.1, actions on the change form need unchained's `ModelAdmin` or `UnchainedMixin`.
- If you override `get_actions()`, use the signature of Django 6.1. With only `(self, request)`,
  actions are shown for selected rows and nowhere else (`unchained.W004`). This works in all versions:

  ```python
  from unchained.admin import ActionLocation


  def get_actions(self, request, action_location=ActionLocation.CHANGE_LIST):
      actions = super().get_actions(request, action_location=action_location)
      if not request.user.is_superuser:
          actions.pop("ship", None)
      return actions
  ```
- The dialog doesn't load a form's own scripts, so use plain widgets, such as
  `forms.DateInput(attrs={"type": "date"})`.

### Action links

Use `link=True` to navigate directly from a row, form or list. Return a URL, or `None` to hide
the link. The third argument is the object for a row or form and `None` for a list.

```python
from django.urls import reverse
from unchained.admin import ModelAdmin, action


class ProjectAdmin(ModelAdmin):
    actions = ["issues"]

    @action(description="View issues", location=["row", "form"], link=True, new_tab=True)
    def issues(self, request, obj):
        if request.user.has_perm("tasks.view_issue"):
            return reverse("admin:tasks_issue_changelist", query={"project__id__exact": obj.pk})
```

Omit `new_tab=True` to stay in the same tab. The method runs when rendering the link, so keep it
free of side effects. Row URLs are built only when the menu opens. The destination must check
permissions itself. Use a regular action for changes, confirmations or selected rows.

## Change forms

Add the class `tab` to fieldsets and inlines to show them as tabs. This works with any admin class.
Tabs with errors show how many, and the first of them is opened.

```python
class CommentInline(TabularInline):
    model = Comment
    classes = ["tab"]


class IssueAdmin(ModelAdmin):
    inlines = [CommentInline]
    fieldsets = [
        (None, {"fields": ["title", "status"]}),  # always visible
        ("Planning", {"fields": ["due", "remind_at"], "classes": ["tab"]}),
    ]
```

To divide a long tab, add the class `tab-section` to the fieldsets after the one with `tab`. They are
shown in the same tab, each under its name:

```python
        ("Planning", {"fields": ["team", "project"], "classes": ["tab"]}),
        ("Dates", {"fields": ["due", "remind_at"], "classes": ["tab-section"]}),
        ("Labels", {"fields": ["labels"], "classes": ["tab"]}),
```

`conditional_fields` shows fields only while others have certain values:

```python
    conditional_fields = {
        "remind_at": {"due": True},  # checked, or not empty; False for the opposite
        "reason": {"status": ["held", "rejected"]},  # one of these
        "address": {"ships": True, "country": "SI"},  # both
    }
```

Hidden fields are still submitted and validated, so don't make them required. If one depends on the
other, check that in the form's `clean()`. Fields of inlines aren't supported.

### In a sheet

`change_form_sheet` opens change forms in a sheet over the list, so you keep your place in it.
Saving closes the sheet and refreshes the list. It needs `unchained.admin.ModelAdmin`:

```python
class IssueAdmin(ModelAdmin):
    change_form_sheet = True
```

The sheet has a link to the full page, which also has the form's actions, history, delete and "Save and
continue editing". Opening a row in a new tab works as usual. Small screens and `list_editable` lists
always use the full page.

The form is a normal page in a frame, so widgets, inlines and their scripts work as they are. These
pages are sent with `X-Frame-Options: SAMEORIGIN`. If you set a Content Security Policy, its
`frame-src` and `frame-ancestors` must allow `'self'`; `frame-ancestors 'none'` makes rows open the
full page instead.

To open other pages this way, see [Sheets](#sheets).

### Unsaved changes

Leaving a change form or an editable list with unsaved changes asks first. To turn that off, set `warn_unsaved = False` on an
admin class, or `UNCHAINED["WARN_UNSAVED"]` for all of them.

## Row panels

Panels unfold below a change list row, like Unfold's expandable rows. They load with htmx when a
row is opened, so each row only carries a small button.

```python
from unchained.admin import ModelAdmin, Panel, TablePanel


class CommentsPanel(TablePanel):
    related_name = "comments"  # reverse foreign key or many-to-many
    fields = ["text", "author"]  # like list_display; methods of the panel work too
    max_rows = 20


class SummaryPanel(Panel):
    template_name = "shop/summary_panel.html"  # gets `object`; extend get_context() for more


@admin.register(Issue)
class IssueAdmin(ModelAdmin):
    list_panels = [SummaryPanel, CommentsPanel]
```

Set `list_panels_open = True` on the admin to start with every row expanded. This is useful
for notes or thumbnails. The list renders all panels together, including lazy ones, so opening
the page makes no extra HTTP requests for panels. Each row can still be collapsed.

Each lazy panel is its own request, to `<admin>/<pk>/panels/<name>/`, made once per row. Set
`lazy = False` on a panel to render it into the page for every row instead. A `TablePanel` then
fetches the related objects of all rows in one query. If a `Panel` of your own needs related data,
load it for all rows at once:

```python
class LabelsPanel(Panel):
    template_name = "shop/labels_panel.html"
    lazy = False

    def prefetch(self, request, objects):
        prefetch_related_objects(objects, "labels")
```

To filter or optimize a `TablePanel`, extend `get_queryset(request, queryset)`. Foreign keys in
`fields` are already joined with `select_related`.

Opening a panel needs view permission for the row's object, and for a `TablePanel` also for the
related model. Tables respect the related admin's queryset and check each object's view permission.
Use the queryset for row restrictions so the limit applies to visible records.
Override `has_permission(request)` on the panel to control access to the panel itself, or
`get_list_panels(request)` on the admin to choose panels per request.

## Sheets

`data-sheet` on a link opens its page in a sheet over the current one, for example a dashboard about
the row's object. It works in columns, panels and your own templates, on every admin page:

```python
@admin.display(description="Customer")
def customer_link(self, order):
    url = reverse("customer_dashboard", args=[order.customer_id])
    return format_html('<a href="{}" data-sheet>{}</a>', url, order.customer)
```

The page is an ordinary view of yours, in a frame. It must allow that, and `is_popup` leaves out the
sidebar if its template extends `admin/base_site.html`:

```python
@staff_member_required
@xframe_options_sameorigin  # from django.views.decorators.clickjacking
def customer_dashboard(request, pk):
    customer = get_object_or_404(Customer, pk=pk)
    context = {**admin.site.each_context(request), "customer": customer, "is_popup": True}
    return render(request, "shop/customer_dashboard.html", context)
```

- Links in the page stay in the sheet, so it can have tabs. Add `target="_blank"` to those that
  shouldn't. A page that can't be framed, like most of the admin, replaces the current one.
- "Open full page" goes to the page the sheet shows. If the link has `target="_blank"`, it uses a new tab.
- Small screens, and clicks with ⌘ or Ctrl, open the page as an ordinary link.
- Closing asks first if a `<textarea>` was changed. To check something else, call `preventDefault()`
  on the `unchained:close` event of the page's `window`.
- A Content Security Policy must allow `'self'` in `frame-src` and `frame-ancestors`.
- Closing doesn't refresh the page below. To edit the row's object, use
  [`change_form_sheet`](#in-a-sheet), which does.

## Autocompletes

`autocomplete_fields` works as in Django, but with a small script of its own instead of select2. To decide what
is suggested, give a field a class of its own. It works in inlines too, as long as the page they
are on uses `unchained.admin.ModelAdmin`.

```python
from unchained.admin import Autocomplete, ModelAdmin, ModelAutocomplete


class ProjectAutocomplete(ModelAutocomplete):  # for foreign keys and many-to-many fields
    search_fields = ["name", "team__name"]  # defaults to those of the related admin
    depends_on = ["team"]  # other fields in the form

    def get_queryset(self, request, queryset, values):
        if team := values.get("team"):
            queryset = queryset.filter(team=team)
        return queryset.select_related("team")

    def get_description(self, project):
        return project.team.name

    def get_icon(self, project):
        return "folder", "blue"


class CountryAutocomplete(Autocomplete):  # for any field, with suggestions from anywhere
    def search(self, request, term, values):
        return [(c.code, c.name) for c in countries.search(term)]

    def get_value_label(self, value):  # the text for a value that is already saved
        return countries.get(value).name


@admin.register(Issue)
class IssueAdmin(ModelAdmin):
    autocomplete_fields = ["team"]
    autocompletes = {"project": ProjectAutocomplete, "country": CountryAutocomplete}
```

`search()` may also return dicts with `value`, `label`, `description` and `icon`. Other options are
`min_length`, `page_size` and `placeholder`; `get_autocompletes(request)` chooses classes per request.

- Changing a field in `depends_on` clears the fields that depend on it. An inline looks for the
  field in the same row first, then in the main form.
- Suggestions need view or add permission for the form's model, and a `ModelAutocomplete` also view
  permission for the related one. Override `has_permission(request)` to change the latter.
- Autocompletes only suggest. To reject other values, use `limit_choices_to` or validate the form.

For a form outside a `ModelAdmin`, such as that of an action, use the widget with a view of your own.
It gets `term` and `page`, and answers like Django's autocomplete view:

```python
from unchained.admin import UrlCombobox, UrlComboboxMultiple


class MoveForm(forms.Form):
    project = forms.ModelChoiceField(
        Project.objects.all(),
        widget=UrlCombobox(reverse_lazy("project_search"), min_length=2, placeholder="Project"),
    )
```

Only the selected objects are loaded for the page. Pages of your own need `{{ form.media }}`.

## Filters

Django's filters work unchanged. These add a small form to the filter's menu, for any `ModelAdmin`:

```python
from unchained.filters import AutocompleteFilter, MultipleChoiceFilter, RangeFilter, TextFilter


class ProjectFilter(AutocompleteFilter):
    autocomplete = ProjectAutocomplete  # optional; needs unchained.admin.ModelAdmin
    multiple = True


class IssueAdmin(ModelAdmin):
    list_filter = [
        ("project", ProjectFilter),
        ("assignee", AutocompleteFilter),  # searches, without loading every user
        ("priority", MultipleChoiceFilter),  # checkboxes, for choices and relations
        ("due", RangeFilter),  # from and to, for dates and numbers
        ("title", TextFilter),
    ]
```

An `AutocompleteFilter` also works from the other side of a relation, for example
`("orders", AutocompleteFilter)` lists the customers of an order. This needs `unchained.admin.ModelAdmin`.

An active autocomplete filter still limits results and bulk actions when a user cannot browse
the related model. They can clear the filter without seeing the related choices.

The first five filters are shown in the toolbar, so put the most used ones first. If there are more,
a "More filters" button opens a side panel with all of them, which stays open while the list
updates. A filter that is in use is always shown in the toolbar, too. To change the number, set
`list_filter_visible` on any admin class, or `UNCHAINED["LIST_FILTER_VISIBLE"]` for all of them:
`None` shows every filter, `0` only a "Filters" button. Phones always get just that button, with the
number of filters in use, and all filters in the panel.

To add the number of rows to each filter choice, use Django's `show_facets = admin.ShowFacets.ALWAYS`.

For one of your own, extend `FormFilter`: return the lookups it uses from `get_parameters()`, and
render inputs with those names in `form_template`, where the filter is `filter`.

For a parameter that isn't a field lookup, there are `SimpleAutocompleteFilter`, `SimpleTextFilter`
and `SimpleMultipleChoiceFilter`. They work like Django's `SimpleListFilter`, but with a form instead
of a link for each choice:

```python
from unchained.filters import SimpleAutocompleteFilter, SimpleTextFilter


class NotInProject(SimpleAutocompleteFilter):
    title = "not in project"
    parameter_name = "not_in_project"
    model = Project  # its admin needs search_fields

    def queryset(self, request, queryset):
        if self.value():
            return queryset.exclude(project=self.value())


class IssueAdmin(ModelAdmin):
    list_filter = [NotInProject]
```

- `value()` is the text, or the primary key as text, and `None` if there is nothing to filter by.
  With `multiple = True`, and in a `SimpleMultipleChoiceFilter`, it is a list.
- A `SimpleAutocompleteFilter` needs `unchained.admin.ModelAdmin`. It also takes an `autocomplete`
  class, with `model` if that is a `ModelAutocomplete`.
- A `SimpleMultipleChoiceFilter` has a checkbox for each of its `lookups()`.
- For other inputs, extend `SimpleFormFilter` and set `form_template`.

## Saved views

`list_views` adds links above a list, for filters you use often. They cost no extra queries:

```python
@admin.register(Issue)
class IssueAdmin(ModelAdmin):
    list_views = {
        "Urgent": {"priority__exact": 4},
        "Open": {"status__exact": ["todo", "review"]},  # any of these
        "Mine": lambda request: {"assignee__id__exact": request.user.pk},
    }
```

A view is what the list has in its URL after you filter, search (`q`) or sort (`o`) it, so set it up
in the browser and copy it from there. For several values use a list, not `__in`. A function is called
on every visit, which also suits dates, and can return `None` to hide the view. To choose views per
request, extend `get_list_views(request)`.

A view stays selected while you filter it further or change the order. "All" comes first and shows
the list without filters.

To change the HTML, override `unchained/list_views.html`.

## Page menus

`UNCHAINED["PAGE_MENUS"]` links related pages, as tabs or as a dropdown in the title:

```python
"PAGE_MENUS": [
    {"items": ["auth.User", "auth.Group"], "display": "dropdown"},
    {
        "object": "shop.Customer",  # "display" is "tabs" by default
        "items": [
            "shop.Customer",
            {"model": "shop.Order", "field": "customer"},
            {"model": "shop.Visit", "field": "customer", "title": "Visits", "icon": "📅"},
            {
                "title": "Report",
                "icon": "chart-line",
                "link": lambda request, pk: reverse("customer_report", args=[pk]),
            },
        ],
    },
]
```

The first group links lists, and is shown on those. A group with an `object` is about one customer:
the first page is its form, the others are lists with only its orders or visits. `field` is the
relation that leads to the object, and may span several, such as `order__customer`, if that is
also in `list_filter`.

- Tabs share a row with those of [saved views](#saved-views). The current page's tab then takes the
  place of "All". On forms, they are below the title.
- The menu stays while you search, filter, use saved views or open and add something from such a list.
  Filtering a list by a customer yourself shows it, too.
- With `unchained.admin.ModelAdmin`, adding from such a list fills in the customer.
- The top bar shows the customer's name, so its filter isn't added to the
  toolbar if it is one of those in "More filters".
- Items take the same options as those of the [sidebar](#settings), except for `badge`. Pages that the
  user may not open are left out, and there is no menu for a single one.
- A list about an object runs one more query, to get that object.

For menus that depend on more than the list or object, add a function or its dotted path. It is
called on every page, also those of your own that extend `admin/base_site.html`, and goes before the
other groups:

```python
"PAGE_MENUS": ["shop.menus.get_menu"]


def get_menu(request, opts, obj):  # opts and obj are None on pages without a model or object
    if request.resolver_match.url_name in {"shop_order_changelist", "shop_report"}:
        return {
            "items": [
                "shop.Order",
                {"title": "Report", "link": "shop_report", "permission": "shop.view_order"},
            ],
        }
```

An item is the current page if its path is that of the request, or set its `active` yourself.

To change the HTML, override `unchained/page_tabs.html`, or `unchained/page_menu.html` for the title.

## Fewer queries

The theme's own row rendering works with any `ModelAdmin`. The classes in `unchained.admin` (`ModelAdmin`,
`TabularInline`, `StackedInline`) also avoid queries that Django repeats:

- Foreign key dropdowns in inlines and `list_editable` lists are fetched once, not once per row.
- Showing filter counts no longer reloads every filter's choices for every other filter.
- The whole table isn't counted on each visit. The theme doesn't show that total; set
  `show_full_result_count = True` if your own templates do.

```python
from unchained.admin import ModelAdmin, TabularInline


class CommentInline(TabularInline):
    model = Comment
```

To add this to other admin classes, use `UnchainedMixin`. For inlines, use `SharedChoicesMixin` and
`AutocompletesMixin`.

### Large tables

Counting all matching rows can be slow. Let users ask for an exact count when they need it.

```python
class EventAdmin(ModelAdmin):
    list_count = "on_demand"
```

Clicking "50+ events" counts the current search and filters without reloading the list.
Use `list_count = False` to skip the total and hide the button. The default is `True`.

Both deferred modes read one extra row to detect the next page. The last page always shows
the exact count. Pagination works the same after requesting a count.

- The page links go up to the next page, and there is no "Show all" link.
- "Select all" still selects matching rows across all pages.
- Group headings have no counts, unless the whole list fits on one page.
- A `paginator` of your own isn't used.

Lists grouped by a field with choices are read group by group, until the page is full.
On later pages, skipping a whole group can also require a count limited to the remaining offset.
Add an index that starts with that field, so that small groups are found quickly.
Foreign key group labels use at most one extra query for the related objects on the page.

`list_totals`, and filter counts when shown, still read all matching rows. High page numbers get
slower, because the database has to skip the rows before them.

### Expensive columns

`Count("comments")` in `get_queryset()` can make the database join and group the comments of every
matching issue to show just 50. Use a subquery instead:

```python
from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce


class IssueAdmin(ModelAdmin):
    list_display = ["title", "comment_count"]

    def get_queryset(self, request):
        comments = (
            Comment.objects.filter(issue=OuterRef("pk"))
            .order_by()
            .values("issue")
            .annotate(n=Count("pk"))
            .values("n")
        )
        return super().get_queryset(request).annotate(n_comments=Coalesce(Subquery(comments), 0))

    def comment_count(self, obj):
        return obj.n_comments
```

PostgreSQL usually calculates it only for the rows on the page. Sorting or filtering by the value
still calculates it for every matching row.

## Icons

Use any name from [lucide.dev](https://lucide.dev/icons) or an emoji. To add your own, or replace
a Lucide icon, drop an SVG into any template directory:

```
templates/unchained/icons/bolt.svg   ->   "bolt"
```

```django
{% load unchained %}{% icon "bolt" %} {% icon "check" color="green" %}
```

```python
from unchained.icons import icon

icon("bolt", color="orange")  # safe HTML, for list_display methods
```

Each shape is written once per page, however often it's used. `manage.py check` reports
misspelled names and suggests close matches.

## Settings

Everything is optional.

```python
UNCHAINED = {
    "SITE_ICON": "rocket",  # icon, emoji or letter; or "SITE_LOGO": "img/logo.svg"
    "SITE_FAVICON": "img/favicon.ico",  # the browser tab's icon
    "ICONS": {"shop.Order": "shopping-cart"},  # or set `icon` on the ModelAdmin
    "STYLES": ["css/admin.css"],  # static paths, loaded after the theme
    "SCRIPTS": ["js/admin.js"],  # loaded after the theme's script
    "THEME": "gray",  # for users who haven't picked one; see "Themes"
    "SEARCH": "shop.admin.search",  # finds records in ⌘K, see "Search"
    "WARN_UNSAVED": True,  # ask before leaving a changed form
    "LIST_FILTER_VISIBLE": 5,  # filters before "More filters"; None shows all
    "SIDEBAR": [
        {"items": ["home", "shop.Order"]},
        {
            "title": "Reports",
            "items": [
                {
                    "title": "Sales",
                    "icon": "chart-line",
                    "link": "reports:sales",
                    "permission": "shop.view_order",  # or a callable taking the request
                    "badge": "shop.admin.open_reports",  # see below
                },
            ],
        },
        "auth",  # every model of an app
        "*",  # everything not listed elsewhere
    ],
    "SITE_LINKS": [  # in the menu under the site name
        {"title": "Handbook", "icon": "book-open", "link": "https://example.com/handbook"},
    ],
    "PAGE_MENUS": [{"items": ["auth.User", "auth.Group"]}],  # see "Page menus"
}
```

The site name comes from `admin.site.site_header`. `"SITE_LINKS"` take the same options as sidebar
items, except for `badge`, and can be found with ⌘K too.

### Search

⌘K goes to the pages in the sidebar, to every other model the user may view, and to the search of each
model. So with many models, the sidebar can list only the main ones: leave out `"*"`, and link the
rest with [page menus](#page-menus). To find records right in the dialog, set `"SEARCH"` to a function, or to its dotted path:

```python
def search(request, term):
    if not request.user.has_perm("shop.view_customer"):
        return []
    return [
        {
            "title": customer.name,
            "link": reverse("admin:shop_customer_change", args=[customer.pk]),
            "description": customer.city,  # optional
            "icon": ("user-round", "blue"),  # optional; or only a name or an emoji
        }
        for customer in Customer.objects.filter(name__icontains=term)[:10]
    ]
```

It is called shortly after the user stops typing. Check permissions and limit the number of results
yourself, as above.

### Collapsible sections

A click on the title of a sidebar section hides its links, except the one to the current page.
Closed sections are remembered per browser in a cookie. Sections without a title are always open.

### Collapsed sidebar

"Collapse sidebar" in the menu under the site name leaves only the icons, with the titles as
tooltips and badges as dots. It's remembered per browser in a cookie. Give your own links an `icon`,
or there is little left of them.

### Sidebar badges

A `sidebar_badge` method on an admin class shows a count next to the model:

```python
class OrderAdmin(admin.ModelAdmin):
    def sidebar_badge(self, request):
        return Order.objects.filter(status="pending").count(), "orange"  # the color is optional
```

For links of your own, set `"badge"` to a callable that takes the request, or to its dotted path.
Nothing is shown for `0` or `None`. Badges are fetched after the page has loaded, so a slow one
doesn't hold it up, but their queries do run on each full page load.

## Styling

The theme's CSS sits in cascade layers, so any ordinary rule in your stylesheet wins. No
`!important`, no build:

```css
:root {
  --u-accent: light-dark(#6d28d9, #a78bfa);
  --u-radius: 4px;
  --u-row-height: 32px;
}
```

All variables are at the top of
[`unchained.css`](../src/unchained/static/unchained/unchained.css). They use `light-dark()`, which
needs Chrome 123, Safari 17.5 or Firefox 120. The menus with row actions need Firefox 125.

### Themes

Each user picks a theme in the menu under the site name: system, light, gray or dark. Gray is a light
theme that is easier on the eyes, with a gray page instead of a white one. The choice is remembered
per browser in a cookie.

To add your own, or leave some out, list the themes to offer, each with a title and an
[icon](#icons):

```python
UNCHAINED = {
    "THEMES": {
        "light": ("Light", "sun"),
        "gray": ("Gray", "sun-dim"),
        "sepia": ("Sepia", "coffee"),
    },
    "THEME": "gray",  # until the user picks one; the first by default
    "STYLES": ["css/admin.css"],
}
```

```css
/* css/admin.css */
[data-theme="sepia"] {
  color-scheme: light; /* or dark: decides the variables you leave out */
  --u-bg: #f4ecd8;
  --u-bg-sidebar: #ebe1c8;
  --u-bg-subtle: #ede3cb;
  --u-bg-hover: #e8ddc2;
  --u-bg-active: #dccfae;
  --u-bg-raised: #fbf6ea;
  --u-bg-control: #fbf6ea; /* inputs and buttons */
  --u-border: #ddd0b3;
  --u-border-strong: #c7b78f;
  --u-text: #3b3226;
  --u-text-muted: #6b5d45;
}
```

The built-in themes are `system`, `light`, `gray` and `dark`. Change their colors in the same way, with
`[data-theme="gray"]`. `system` has no `data-theme`: it is light or dark, like the user's device.
With a single theme, the menu has no theme buttons.
