#!/usr/bin/env python3
"""Time the same change list in Django's admin, Unfold and unchained.

Usage: uv run --with django-unfold==0.110 python scripts/benchmark.py

Each number is a whole request (middleware, queries and rendering) with DEBUG=False, for a plain
ModelAdmin with the demo's data. Prints Markdown tables. The page weight is that of the HTML and
the CSS and JavaScript files it links to, uncompressed and with each file gzipped.

--complex uses the columns of benchmark_rows.py instead, and shows how much of the time is spent
rendering the page, and how much of that is the columns' own code, which no theme can change. It
also adds a dozen row actions, which Django's admin doesn't have.
"""

import argparse
import gzip
import json
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIZES = [10, 20, 50, 100]
COMPLEX_SIZES = [25, 100]
ROW_ACTIONS = 12
THEMES = {"django": "Django admin", "unfold": "Unfold", "unchained": "**unchained**"}
APPS = {
    "django": [],
    "unfold": ["unfold"],
    "unchained": ["unchained"],
}


def with_row_actions(theme, columns, base, list_display):
    """The admin class with the actions, in each theme's own way."""
    names = [f"bench_action_{i}" for i in range(ROW_ACTIONS)]
    if theme == "unfold":
        from unfold.decorators import action

        options, extra = {}, {"actions_row": names}
        bases = (columns, base)
    else:
        from unchained.admin import UnchainedMixin, action

        options, extra = {"location": "row"}, {"actions": names}
        bases = (columns, UnchainedMixin, base)

    def create(i):
        def run(self, request, *args):
            pass

        run.__name__ = names[i]
        return action(description=f"Action {i}", icon="mail", permissions=["change"], **options)(
            run
        )

    methods = {name: create(i) for i, name in enumerate(names)}
    return type("IssueAdmin", bases, {"list_display": list_display, **methods, **extra})


def page_weight(html):
    """{"HTML" | "CSS" | "JS": [bytes, gzipped bytes]} of a page and its static files."""
    from django.contrib.staticfiles import finders

    files = {"HTML": [html], "CSS": [], "JS": []}
    links = re.findall(r'<(?:link|script)\b[^>]*?(?:href|src)="/static/([^"?]+)"', html.decode())
    for name in dict.fromkeys(links):
        kind = {".css": "CSS", ".js": "JS"}.get(Path(name).suffix)
        if kind:
            files[kind].append(Path(finders.find(name)).read_bytes())
    return {
        kind: [sum(map(len, found)), sum(len(gzip.compress(data)) for data in found)]
        for kind, found in files.items()
    }


def measure(theme, requests, is_complex):
    """Runs in a process of its own, so that themes can't affect each other."""
    sys.path.insert(0, str(ROOT / "demo"))

    import django
    import settings as demo
    from benchmark_rows import COLUMNS, NAMES
    from benchmark_rows import TEMPLATES as ROW_TEMPLATES
    from django.conf import settings

    loaders = [
        "django.template.loaders.app_directories.Loader",
        ("django.template.loaders.locmem.Loader", ROW_TEMPLATES),
    ]
    settings.configure(
        SECRET_KEY="benchmark",
        DEBUG=False,
        ALLOWED_HOSTS=["*"],
        ROOT_URLCONF="benchmark_urls",
        DEFAULT_AUTO_FIELD=demo.DEFAULT_AUTO_FIELD,
        USE_TZ=True,
        STATIC_URL="/static/",
        # SimpleAdminConfig skips the demo's admin.py, which only works with unchained.
        INSTALLED_APPS=[
            *APPS[theme],
            "django.contrib.admin.apps.SimpleAdminConfig",
            "django.contrib.auth",
            "django.contrib.contenttypes",
            "django.contrib.sessions",
            "django.contrib.messages",
            "django.contrib.staticfiles",
            "tasks",
        ],
        MIDDLEWARE=demo.MIDDLEWARE,
        TEMPLATES=[
            {
                **demo.TEMPLATES[0],
                "DIRS": [],
                "APP_DIRS": False,
                "OPTIONS": {
                    **demo.TEMPLATES[0]["OPTIONS"],
                    # What APP_DIRS uses without DEBUG, and the templates of benchmark_rows.py.
                    "loaders": [("django.template.loaders.cached.Loader", loaders)],
                },
            }
        ],
        DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
    )
    django.setup()

    from types import ModuleType

    from django.contrib import admin
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.template.response import TemplateResponse
    from django.test import Client
    from django.urls import clear_url_caches, path
    from tasks.models import Issue, Label, Project, Team

    if theme == "unfold":
        from unfold.admin import ModelAdmin  # Unfold only styles its own class fully
    else:
        from django.contrib.admin import ModelAdmin

    class IssueAdmin(ModelAdmin):
        list_display = ["title", "status", "priority", "project", "due", "blocked"]
        list_filter = ["status", "priority", "project", "blocked"]
        list_select_related = ["project"]
        search_fields = ["title"]

    if is_complex:
        scenarios = {
            name: type("IssueAdmin", (columns, IssueAdmin), {"list_display": NAMES})
            for name, columns in COLUMNS.items()
        }
        if theme != "django":
            scenarios[f"templates and {ROW_ACTIONS} row actions"] = with_row_actions(
                theme, COLUMNS["templates"], IssueAdmin, NAMES
            )
    else:
        scenarios = {"simple": IssueAdmin}
    admin.site.register(Issue, IssueAdmin)
    admin.site.register([Project, Team, Label], ModelAdmin)
    urls = ModuleType("benchmark_urls")
    urls.urlpatterns = [path("admin/", admin.site.urls)]
    sys.modules["benchmark_urls"] = urls

    call_command("migrate", verbosity=0)
    call_command("seed", issues=1000, stdout=open("/dev/null", "w"))
    client = Client()
    client.force_login(get_user_model().objects.get(username="admin"))

    rendering = []
    render = TemplateResponse.render

    def timed_render(self):
        start = time.perf_counter()
        try:
            return render(self)
        finally:
            rendering.append(time.perf_counter() - start)

    TemplateResponse.render = timed_render

    output = []
    for scenario, admin_class in scenarios.items():
        model_admin = admin_class(Issue, admin.site)
        admin.site._registry[Issue] = model_admin
        urls.urlpatterns[:] = [path("admin/", admin.site.urls)]
        clear_url_caches()
        for size in COMPLEX_SIZES if is_complex else SIZES:
            admin_class.list_per_page = size
            times, render_times, column_times = [], [], []
            objects = list(Issue.objects.select_related("project").order_by("-pk")[:size])
            for i in range(requests + 10):
                rendering.clear()
                start = time.perf_counter()
                response = client.get("/admin/tasks/issue/")
                elapsed = time.perf_counter() - start
                if is_complex:
                    start = time.perf_counter()
                    for obj in objects:
                        for name in NAMES:
                            getattr(model_admin, name)(obj)
                    in_columns = time.perf_counter() - start
                if i < 10:  # the first ones fill caches
                    continue
                times.append(elapsed * 1000)
                render_times.append(sum(rendering) * 1000)
                if is_complex:
                    column_times.append(in_columns * 1000)
            html = response.content
            assert response.status_code == 200
            assert html.count(b'name="_selected_action"') == size
            assert not is_complex or html.count(b'<div class="bar">') == size * 2
            menu_times = []
            if "row actions" in scenario:
                if theme == "unfold":  # every row has every action
                    assert html.count(b"/bench-action-") + html.count(b"/bench_action_") >= (
                        size * ROW_ACTIONS
                    )
                else:  # a row's menu is fetched when it is opened
                    assert html.count(b'<td class="row-actions"><button') == size
                    url = f"/admin/tasks/issue/{objects[0].pk}/actions/"
                    for _ in range(requests):
                        start = time.perf_counter()
                        response = client.get(url)
                        menu_times.append((time.perf_counter() - start) * 1000)
                    assert response.content.count(b"bench_action_") == ROW_ACTIONS
            output.append(
                {
                    "key": [scenario, size],
                    "times": times,
                    "render": render_times,
                    "columns": column_times,
                    "menu": menu_times,
                    "bytes": len(html),
                    "weight": page_weight(html),
                }
            )
    json.dump(output, sys.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--requests", type=int, help="per size, in each round")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--complex", action="store_true", help="use rows with many custom columns")
    parser.add_argument("--theme", choices=THEMES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.requests = args.requests or (10 if args.complex else 40)
    if args.theme:
        return measure(args.theme, args.requests, args.complex)

    results = {}
    for _ in range(args.rounds):  # alternate, so that a busy moment doesn't hit one theme
        for theme in THEMES:
            command = [sys.executable, __file__, "--theme", theme, "--requests", str(args.requests)]
            if args.complex:
                command.append("--complex")
            output = subprocess.run(command, check=True, stdout=subprocess.PIPE).stdout
            for data in json.loads(output):
                found = results.setdefault((theme, *data["key"]), data)
                if found is not data:
                    for key in ("times", "render", "columns", "menu"):
                        found[key] += data[key]

    def table(title, cell, scenario="simple", sizes=SIZES):
        print(f"\n| {title} | " + " | ".join(f"{size} rows" for size in sizes) + " |")
        print("|---" * (len(sizes) + 1) + "|")
        for theme, name in THEMES.items():
            if (theme, scenario, sizes[0]) not in results:
                continue
            cells = [cell(results[theme, scenario, size]) for size in sizes]
            print(f"| {name} | " + " | ".join(cells) + " |")

    def median(key):
        return lambda data: f"{statistics.median(data[key]):.1f} ms"

    def html(data):
        return f"{data['bytes'] / 1024:.0f} KiB"

    if not args.complex:
        table("Response time", median("times"))
        table("HTML", html)
        print("\n| Page weight, 100 rows (gzipped) | HTML | CSS | JS |\n|---|---|---|---|")
        for theme, name in THEMES.items():
            weight = results[theme, "simple", SIZES[-1]]["weight"].values()
            cells = [f"{size / 1024:.0f} ({zipped / 1024:.0f}) KiB" for size, zipped in weight]
            print(f"| {name} | " + " | ".join(cells) + " |")
        return
    for scenario in dict.fromkeys(scenario for _theme, scenario, _size in results):
        print(f"\n### Columns with {scenario}")
        for title, cell in {
            "Response time": median("times"),
            "Rendering the page": median("render"),
            "The columns' own code": median("columns"),
            "HTML": html,
        }.items():
            table(title, cell, scenario, COMPLEX_SIZES)
        menu = results["unchained", scenario, COMPLEX_SIZES[0]]
        if menu["menu"]:
            print(f"\nOpening the menu of a row in unchained: {median('menu')(menu)}")


if __name__ == "__main__":
    main()
