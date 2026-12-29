<img src="assets/icon.svg" width="64" height="64" alt="">

# unchained

> **This is AI slop.** The code, tests and docs were written with AI. Read the code before you rely
> on it, and don't expect support or a stable API.

A slim theme for the Django admin: plain CSS, htmx and Lucide icons, with no build step.
Works with your existing `ModelAdmin` classes. Requires Django 5.2+ and Python 3.12+.

![Change list grouped by status](assets/screenshot.png)

## Install

Not on PyPI, so install a tagged version from GitHub:

```sh
uv add "django-unchained-admin @ git+https://github.com/matevz-ap/django-unchained-admin" --tag v0.10.0
# or
pip install "django-unchained-admin @ git+https://github.com/matevz-ap/django-unchained-admin@v0.10.0"
```

Then add it to your settings:

```python
INSTALLED_APPS = [
    "unchained",  # before django.contrib.admin
    "django.contrib.admin",
    ...,
]
```

That is all the theme needs. The extras below are opt-in, most of them through
`unchained.admin.ModelAdmin`:

```python
from unchained.admin import ModelAdmin


@admin.register(Issue)
class IssueAdmin(ModelAdmin):
    icon = "circle-dot"
    list_group_by = "status"
    list_views = {"Urgent": {"priority__exact": 4}}
```

## What it can do

All of it is described in the [reference](docs/reference.md).

- **Lists:** [grouping](docs/reference.md#grouped-lists), [totals](docs/reference.md#totals),
  [saved views](docs/reference.md#saved-views), [row panels](docs/reference.md#row-panels),
  [pages in a sheet](docs/reference.md#sheets), [more filters](docs/reference.md#filters) and [optional counts](docs/reference.md#large-tables)
- **Forms:** [tabs, conditional fields, a sheet over the list](docs/reference.md#change-forms) and
  [autocompletes](docs/reference.md#autocompletes) without select2
- **Actions:** [on rows, forms and lists](docs/reference.md#actions), with dialogs
- **Navigation:** [sidebar and ⌘K search](docs/reference.md#settings),
  [page menus](docs/reference.md#page-menus)
- **Looks:** [themes and CSS variables](docs/reference.md#styling), [icons](docs/reference.md#icons)

## Try the demo

```sh
uv venv && uv pip install -e .
cd demo
../.venv/bin/python manage.py migrate
../.venv/bin/python manage.py seed        # creates admin / admin
../.venv/bin/python manage.py runserver
```

## Size and speed

One synthetic benchmark, not a promise about your admin. It is a plain list with 100 rows, six simple
columns and four filters, and none of the extras above.

| Uncompressed (gzipped) | HTML | CSS | JS |
|---|---|---|---|
| Django admin | 66 (6) KiB | 51 (11) KiB | 289 (86) KiB |
| Unfold 0.110 | 362 (13) KiB | 354 (41) KiB | 687 (222) KiB |
| unchained | 66 (6) KiB | 45 (10) KiB | 74 (24) KiB |

| Median server time, 100 rows | Simple columns | 12 custom columns |
|---|---|---|
| Django admin | 19 ms | 31 ms |
| Unfold 0.110 | 32 ms | 47 ms |
| unchained | 6 ms | 17 ms |

- Sizes cover the page and the CSS and JavaScript files it links to. Browsers cache those files, so
  they mostly matter on the first visit. Extras add more: autocompletes 20 KiB, uncompressed. Forms also load Django's own scripts.
- Times are for requests made in-process on an Apple M2 Pro, with Python 3.12, Django 6.1.4, 1,000
  rows in in-memory SQLite and `DEBUG=False`. They leave out the network and the browser.
- The gain comes from rendering rows with less work. Slow queries and slow columns stay slow, and
  with fewer rows the difference is a few milliseconds.
- Unfold has features that this theme doesn't.

To run it yourself:

```sh
uv run --with django-unfold==0.110 python scripts/benchmark.py            # sizes, simple columns
uv run --with django-unfold==0.110 python scripts/benchmark.py --complex  # custom columns
```

## Good to know

- Row rendering relies on private parts of Django's admin, so a new Django version may break it.
- Django 5.2 and 6.0 lack actions on the change form, so the theme adds them, but only for its own
  `ModelAdmin` and `UnchainedMixin`. See [actions](docs/reference.md#actions).
- It needs a recent browser: Chrome 123, Safari 17.5 or Firefox 125.
- The theme's own texts are in English. Those that Django has too are translated.
- Filters, sorting, search and pagination swap `<main>` with htmx. Popups and `list_editable`
  lists use normal page loads, because Django's scripts bind to those rows once.
- It works under a strict Content Security Policy, without inline scripts or styles.
  Nonces need Django 6.1, because the admin of older versions doesn't support them.

## Development

```sh
uv run python demo/manage.py test tests
uv run ruff check .

# Optional browser tests
uv run --with playwright python -m playwright install chromium
uv run --with playwright python demo/manage.py test browser_tests

# Maintainers only, to update htmx or Lucide
uv run python scripts/update_vendor.py
```

## License

[MIT](LICENSE). The bundled Lucide icons have [their own license](src/unchained/LICENSE.lucide).
