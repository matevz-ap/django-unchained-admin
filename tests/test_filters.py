import datetime
import re
from contextlib import contextmanager
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import RequestFactory, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import path, reverse
from django.utils import timezone
from tasks.admin import (
    CommentInline,
    IssueAdmin,
    LabelAdmin,
    ProjectAutocomplete,
    RegionAutocomplete,
    TeamAdmin,
)
from tasks.models import Issue, Label, Project, Team

from unchained.admin import (
    Autocomplete,
    ModelAutocomplete,
    TabularInline,
    UnchainedMixin,
)
from unchained.filters import (
    AutocompleteFilter,
    MultipleChoiceFilter,
    RangeFilter,
    SimpleAutocompleteFilter,
    SimpleMultipleChoiceFilter,
    SimpleTextFilter,
    TextFilter,
    check_filters,
)

from .base import AdminTestCase


class NotInProject(SimpleAutocompleteFilter):
    title = "avoid"
    parameter_name = "avoid"
    model = Project

    def queryset(self, request, queryset):
        if self.value():
            return queryset.exclude(project=self.value())


class InProjects(SimpleAutocompleteFilter):
    title = "any"
    parameter_name = "any"
    model = Project
    autocomplete = ProjectAutocomplete
    multiple = True

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(project__in=self.value())


class Ending(SimpleTextFilter):
    title = "ending"
    parameter_name = "ending"

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(title__endswith=self.value())


class Size(SimpleMultipleChoiceFilter):
    title = "size"
    parameter_name = "size"

    def lookups(self, request, model_admin):
        return [(1, "Small"), (2, "Medium"), (3, "Large")]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(priority__in=self.value())


class AutocompleteTests(AdminTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.other_team = Team.objects.create(name="Beta")
        Project.objects.create(name="<Other>", team=cls.other_team)

    def url_for(self, name):
        return reverse("admin:tasks_issue_autocomplete", args=[name])

    def results(self, name, **params):
        response = self.client.get(self.url_for(name), params)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def texts(self, name, **params):
        return [item["text"] for item in self.results(name, **params)["results"]]

    def combobox_url(self, html, name):
        match = re.search(
            rf'<select name="{name}".*?<u-combobox[^>]* data-url="([^"]+)"', html, re.S
        )
        return match[1].replace("&amp;", "&")

    def login_with(self, *codenames):
        staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename__in=codenames))
        self.client.force_login(staff)

    def test_autocomplete_fields_use_django_view_without_select2(self):
        html = self.get(reverse("admin:tasks_issue_add"))
        self.assertNotIn("select2", html)
        self.assertEqual(html.count("unchained/combobox.js"), 1)
        for field in ("team", "assignee", "labels", "comments-0-author"):
            with self.subTest(field=field):
                url = self.combobox_url(html, field)
                self.assertTrue(url.startswith(reverse("admin:autocomplete")))
                self.get(url + "&term=a")

    def test_form_has_only_the_selected_options(self):
        bug, copy = Label.objects.create(name="Bug"), Label.objects.create(name="Copy")
        Label.objects.create(name="Unused")
        issue = Issue.objects.create(title="X", project=self.project, region="SI")
        issue.labels.set([bug, copy])
        html = self.get(reverse("admin:tasks_issue_change", args=[issue.pk]))
        self.assertIn(f'<option value="{self.project.pk}" selected>Launch</option>', html)
        self.assertIn('<option value="SI" selected>Slovenia</option>', html)
        self.assertIn(f'<option value="{bug.pk}" selected>Bug</option>', html)
        self.assertIn(f'<option value="{copy.pk}" selected>Copy</option>', html)
        for text in ("Unused", "&lt;Other&gt;", "Austria"):
            self.assertNotIn(f">{text}</option>", html)

    def test_saving(self):
        issue = Issue.objects.create(title="X")
        label = Label.objects.create(name="Bug")
        data = {
            "title": "X", "status": "todo", "priority": 1, "region": "SI",
            "project": self.project.pk, "team": "", "assignee": self.user.pk,
            "labels": [label.pk], "comments-TOTAL_FORMS": 1, "comments-INITIAL_FORMS": 0,
            "comments-0-author": self.user.pk, "comments-0-text": "Hi",
        }  # fmt: skip
        url = reverse("admin:tasks_issue_change", args=[issue.pk])
        self.assertEqual(self.client.post(url, data).status_code, 302)
        issue.refresh_from_db()
        self.assertEqual((issue.region, issue.project, issue.team), ("SI", self.project, None))
        self.assertEqual(list(issue.labels.all()), [label])
        self.assertEqual(issue.comments.get().author, self.user)
        # An invalid form shows what was submitted.
        html = self.client.post(url, {**data, "title": ""}).content.decode()
        self.assertIn(f'<option value="{self.project.pk}" selected>Launch</option>', html)
        self.assertIn('<option value="SI" selected>Slovenia</option>', html)

    def test_model_results(self):
        item = self.results("project", term="launch")["results"][0]
        self.assertEqual((item["id"], item["text"]), (str(self.project.pk), "Launch"))
        self.assertEqual(item["description"], "Alpha")
        self.assertIn('data-color="blue"', item["icon"])
        self.assertEqual(self.texts("project", term="beta"), ["<Other>"])  # by team__name
        self.assertEqual(self.texts("project"), ["<Other>", "Launch"])

    def test_depends_on(self):
        self.assertEqual(self.texts("project", **{"values.team": self.team.pk}), ["Launch"])
        self.assertEqual(len(self.texts("project", **{"values.team": ""})), 2)
        # Only declared fields are passed on.
        with mock.patch.object(ProjectAutocomplete, "depends_on", []):
            self.assertEqual(len(self.texts("project", **{"values.team": self.team.pk})), 2)

    def test_results_from_elsewhere(self):
        self.assertEqual(
            self.results("region", term="sl"),
            {
                "results": [{"id": "SI", "text": "Slovenia", "description": "SI"}],
                "pagination": {"more": False},
            },
        )
        with mock.patch.object(RegionAutocomplete, "min_length", 2):
            self.assertEqual(self.texts("region", term="s"), [])
            self.assertEqual(self.texts("region", term="sl"), ["Slovenia"])

    def test_pages(self):
        def generator(self, request, term, values):
            yield from ((n, n) for n in range(5))

        for search in (generator, lambda *args: [(n, n) for n in range(5)]):
            with (
                mock.patch.object(RegionAutocomplete, "page_size", 2),
                mock.patch.object(RegionAutocomplete, "search", search),
            ):
                pages = [self.results("region", page=n) for n in (1, 2, 3, "x")]
                self.assertEqual(
                    [[item["id"] for item in page["results"]] for page in pages],
                    [["0", "1"], ["2", "3"], ["4"], ["0", "1"]],
                )
                self.assertEqual(
                    [page["pagination"]["more"] for page in pages], [True, True, False, True]
                )

    def test_limit_choices_to(self):
        field = Issue._meta.get_field("project")
        with mock.patch.object(field.remote_field, "limit_choices_to", {"name": "Launch"}):
            self.assertEqual(self.texts("project"), ["Launch"])

    def test_unknown_names(self):
        for name in ("nope", "title", "team", "x.author", "list_filter.nope", "list_filter.due"):
            with self.subTest(name=name):
                self.assertEqual(self.client.get(self.url_for(name)).status_code, 404)

    def test_permissions(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url_for("project")).status_code, 302)
        self.login_with("view_project")  # but not the issues that use it
        for name in ("project", "region"):
            self.assertEqual(self.client.get(self.url_for(name)).status_code, 403)

    def test_related_permission(self):
        self.login_with("change_issue")
        self.assertEqual(self.client.get(self.url_for("project")).status_code, 403)
        self.assertEqual(self.client.get(self.url_for("region")).status_code, 200)
        # The filters need it as well.
        html = self.get()
        self.assertNotIn('data-filter-title="project"', html)
        self.assertNotIn('data-filter-title="assignee"', html)

    def test_inline(self):
        class AuthorAutocomplete(ModelAutocomplete):
            search_fields = ["username"]

        with (
            mock.patch.object(CommentInline, "autocompletes", {"author": AuthorAutocomplete}),
        ):
            url = self.combobox_url(
                self.get(reverse("admin:tasks_issue_add")), "comments-__prefix__-author"
            )
            self.assertEqual(url, self.url_for("commentinline.author"))
            self.assertEqual(self.texts("commentinline.author", term="bo"), ["boss"])
            self.login_with("change_issue", "view_user")
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_mistakes_are_reported(self):
        class NoSearchFields(ModelAutocomplete):
            pass

        class Mine(Autocomplete):
            pass

        def ids(model_admin):
            return [error.id for error in model_admin.check()]

        for attrs, expected in (
            ({"autocompletes": {"nope": Mine}}, ["unchained.E004"]),
            ({"autocompletes": {"region": str}}, ["unchained.E004"]),
            ({"autocompletes": {"region": NoSearchFields}}, ["unchained.E004"]),
            ({"autocompletes": {"region": Mine}}, []),
            ({"autocompletes": {"comments": Mine}}, ["unchained.E004"]),
            ({"list_filter": [("title", AutocompleteFilter)]}, ["unchained.E004"]),
            # The model that points here has no admin with search_fields.
            ({"list_filter": [("comments", AutocompleteFilter)]}, ["unchained.E004"]),
            ({"list_filter": [("project__nope", AutocompleteFilter)]}, ["unchained.E005"]),
            ({"list_filter": [NotInProject, InProjects]}, []),
            ({"list_filter": [type("F", (NotInProject,), {"model": None})]}, ["unchained.E005"]),
            (
                {"list_filter": [type("F", (NotInProject,), {"model": Issue.labels.through})]},
                ["unchained.E004"],
            ),
        ):
            with self.subTest(attrs=attrs):
                bad = type("Bad", (IssueAdmin,), attrs)
                found = [i for i in ids(bad(Issue, admin.site)) if i.startswith("unchained")]
                self.assertEqual(found, expected)

        inline = type("I", (TabularInline,), {"model": Project, "autocompletes": {"name": Mine}})
        self.assertEqual(ids(inline(Team, admin.site)), ["unchained.E004"])


class FilterTests(AdminTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        Issue.objects.all().delete()
        cls.other = Project.objects.create(name="Other", team=cls.team)
        cls.issues = [
            Issue.objects.create(
                title=f"Issue {n}",
                priority=n,
                project=[None, cls.project, cls.other][n - 1],
                due=datetime.date(2026, 3, n),
            )
            for n in (1, 2, 3)
        ]
        for n, issue in enumerate(cls.issues):
            created = datetime.datetime(2026, 3, 1 + n, 23, 30)
            Issue.objects.filter(pk=issue.pk).update(created=timezone.make_aware(created))

    def titles(self, query, list_filter=None):
        with mock.patch.object(IssueAdmin, "list_filter", list_filter or IssueAdmin.list_filter):
            html = self.get(f"{self.url}?{query}")
        return sorted(int(n) for n in re.findall(r">Issue (\d)</a>", html)), html

    def summary(self, html, title):
        found = re.search(rf'data-filter-title="{title}">\s*<summary>[^<]*(?:<b>(.*?)</b>)?', html)
        return found[1]

    def test_autocomplete(self):
        name, pk = "project__id__exact", self.project.pk
        found, html = self.titles(f"{name}={pk}")
        self.assertEqual(found, [2])
        self.assertEqual(self.summary(html, "project"), "Launch")
        self.assertIn(f'<option value="{pk}" selected>Launch</option>', html)
        self.assertNotIn(">Other</option>", html)
        found, html = self.titles(f"{name}={pk}&{name}={self.other.pk}")
        self.assertEqual(found, [2, 3])
        self.assertEqual(self.summary(html, "project"), "Launch +1")
        found, html = self.titles("project__isnull=True")
        self.assertEqual((found, self.summary(html, "project")), ([1], "No project"))

    @contextmanager
    def registered(self, model, base, list_filter):
        """The demo's plain admin class with a filter that needs unchained's ModelAdmin."""
        cls = type(base.__name__, (UnchainedMixin, base), {"list_filter": list_filter})
        model_admin = cls(model, admin.site)
        with mock.patch.dict(admin.site._registry, {model: model_admin}):
            urls = type("Urls", (), {"urlpatterns": [path("admin/", admin.site.urls)]})
            with override_settings(ROOT_URLCONF=urls):
                yield model_admin

    def test_autocomplete_of_a_reverse_relation(self):
        class Several(AutocompleteFilter):
            multiple = True

        beta = Team.objects.create(name="Beta")
        Team.objects.create(name="Empty")
        third = Project.objects.create(name="Third", team=beta)
        url = reverse("admin:tasks_team_changelist")

        def teams(query=""):
            html = self.get(f"{url}?{query}")
            return re.findall(r">(Alpha|Beta|Empty)</a>", html), html

        with self.registered(Team, TeamAdmin, [("projects", Several)]) as team_admin:
            name = "projects__id__exact"
            found, html = teams(f"{name}={self.project.pk}")
            self.assertEqual(found, ["Alpha"])
            self.assertEqual(self.summary(html, "project"), "Launch")
            # A team with two of the projects is listed once.
            query = "&".join(f"{name}={p.pk}" for p in (self.project, self.other, third))
            self.assertEqual(teams(query)[0], ["Alpha", "Beta"])
            self.assertEqual(teams("projects__isnull=True")[0], ["Empty"])

            data_url = re.search(r'<u-combobox[^>]* data-url="([^"]+)"', html)[1]
            results = self.client.get(data_url, {"term": "thi"}).json()["results"]
            self.assertEqual([(r["id"], r["text"]) for r in results], [(str(third.pk), "Third")])

            self.assertEqual(team_admin.check(), [])
            plain = type("Plain", (admin.ModelAdmin,), {"list_filter": team_admin.list_filter})
            self.assertEqual(
                [e.id for e in check_filters(plain(Team, admin.site))], ["unchained.E005"]
            )

            staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
            staff.user_permissions.add(Permission.objects.get(codename="view_team"))
            self.client.force_login(staff)
            self.assertEqual(self.client.get(data_url).status_code, 403)

    def test_autocomplete_of_a_reverse_many_to_many(self):
        label = Label.objects.create(name="Bug")
        Label.objects.create(name="Unused")
        self.issues[0].labels.add(label)
        name = Issue._meta.get_field("labels").related_query_name()
        with self.registered(Label, LabelAdmin, [(name, AutocompleteFilter)]):
            url = reverse("admin:tasks_label_changelist")
            html = self.get(f"{url}?{name}__id__exact={self.issues[0].pk}")
        self.assertIn(">Bug</a>", html)
        self.assertNotIn(">Unused</a>", html)

    def test_selected_labels_respect_both_querysets(self):
        project = Project.objects.create(name="Out of scope", team=self.team)
        query = f"project__id__exact={project.pk}"
        related = admin.site.get_model_admin(Project)
        visible = Project.objects.exclude(pk=project.pk)
        with mock.patch.object(related, "get_queryset", return_value=visible):
            for kind in (AutocompleteFilter, MultipleChoiceFilter):
                found, html = self.titles(query, [("project", kind)])
                self.assertEqual(found, [])
                self.assertNotIn(project.name, html)
        with (
            override_settings(UNCHAINED={}),
            mock.patch.object(ProjectAutocomplete, "get_queryset", return_value=visible),
        ):
            self.assertNotIn(project.name, self.titles(query)[1])

    def test_active_single_choice_still_filters(self):
        Project.objects.filter(pk=self.other.pk).delete()
        found, _ = self.titles(
            f"project__id__exact={self.project.pk}", [("project", MultipleChoiceFilter)]
        )
        self.assertEqual(found, [2])

    def shown(self, query=""):
        """Titles of the filters in the toolbar, and of those in the panel."""
        parts = self.get(f"{self.url}?{query}").partition('<dialog id="filter-panel"')
        return [re.findall(r'data-filter-title="(.*?)"', part) for part in (parts[0], parts[2])]

    def test_filter_panel(self):
        Team.objects.create(name="Beta")  # Django leaves out a relation with one choice
        first = ["status", "priority", "project", "assignee", "due"]
        every = [*first, "title", "team"]
        self.assertEqual(self.shown(), [first, every])
        # One in use is shown, but an empty input isn't in use.
        self.assertEqual(self.shown("title__icontains=Issue"), [[*first, "title"], every])
        self.assertEqual(self.shown("title__icontains="), [first, every])
        # The panel doesn't vanish while it's used, even if the toolbar has every filter.
        query = f"title__icontains=Issue&project__team__id__exact={self.team.pk}"
        with override_settings(UNCHAINED={}):  # without a menu about the team
            self.assertEqual(self.shown(query), [every, every])
        with override_settings(UNCHAINED={"LIST_FILTER_VISIBLE": 1}):
            self.assertEqual(self.shown()[0], ["status"])
            with mock.patch.object(IssueAdmin, "list_filter_visible", None, create=True):
                self.assertEqual(self.shown(), [every, []])
                # Phones still get the button, for a panel with the filters of the toolbar.
                self.assertIn('class="more-filters phone-only"', self.get())
        with mock.patch.object(IssueAdmin, "list_filter_visible", 0, create=True):
            self.assertEqual(self.shown(), [[], every])
            self.assertRegex(self.get(), r"</svg>Filters</button>")

    def test_number_of_filters_in_use(self):
        def number(query):
            found = re.search(
                r'<b class="phone-only">(\d+)</b></button>', self.get(f"{self.url}?{query}")
            )
            return found and found[1]

        self.assertIsNone(number(""))
        self.assertIsNone(number("title__icontains="))
        self.assertEqual(number("title__icontains=Issue&status__exact=todo"), "2")

    def test_filter_panel_adds_no_queries(self):
        with CaptureQueriesContext(connection) as with_panel:
            self.get(f"{self.url}?_facets=True")
        with (
            mock.patch.object(IssueAdmin, "list_filter_visible", None, create=True),
            self.assertNumQueries(len(with_panel)),
        ):
            self.get(f"{self.url}?_facets=True")

    def test_autocomplete_view_of_a_filter(self):
        _found, html = self.titles("")
        url = reverse("admin:tasks_issue_autocomplete", args=["list_filter.project"])
        self.assertIn(f'data-url="{url}"', html)
        texts = [item["text"] for item in self.client.get(url, {"term": "oth"}).json()["results"]]
        self.assertEqual(texts, ["Other"])

    def test_autocomplete_across_relations(self):
        filters = [("project__team", AutocompleteFilter)]
        found, html = self.titles(f"project__team__id__exact={self.team.pk}", filters)
        self.assertEqual((found, self.summary(html, "team")), ([2, 3], "Alpha"))
        self.assertIn("model_name=project&amp;field_name=team", html)

    def test_autocomplete_of_a_plain_field(self):
        class RegionFilter(AutocompleteFilter):
            autocomplete = RegionAutocomplete

        Issue.objects.filter(title="Issue 3").update(region="SI")
        found, html = self.titles("region__exact=SI", [("region", RegionFilter)])
        self.assertEqual((found, self.summary(html, "region")), ([3], "Slovenia"))

    def test_simple_autocomplete(self):
        filters = [NotInProject, InProjects]
        pk = self.project.pk
        found, html = self.titles(f"avoid={pk}", filters)
        self.assertEqual((found, self.summary(html, "avoid")), ([1, 3], "Launch"))
        self.assertIn(f'<option value="{pk}" selected>Launch</option>', html)
        found, html = self.titles(f"any={pk}&any={self.other.pk}", filters)
        self.assertEqual((found, self.summary(html, "any")), ([2, 3], "Launch +1"))
        found, html = self.titles("avoid=&any=", filters)
        self.assertEqual((found, self.summary(html, "avoid")), ([1, 2, 3], None))

        with mock.patch.object(IssueAdmin, "list_filter", filters):
            self.assertRedirects(self.client.get(f"{self.url}?avoid=x"), self.url + "?e=1")
            for name in ("avoid", "any"):
                url = reverse("admin:tasks_issue_autocomplete", args=[f"list_parameter.{name}"])
                self.assertIn(f'data-url="{url}"', html)
                results = self.client.get(url, {"term": "oth"}).json()["results"]
                self.assertEqual([r["text"] for r in results], ["Other"])
            self.assertEqual(results[0]["description"], "Alpha")  # from the custom class
            url = reverse("admin:tasks_issue_autocomplete", args=["list_parameter.nope"])
            self.assertEqual(self.client.get(url).status_code, 404)

        plain = type("Plain", (admin.ModelAdmin,), {"list_filter": filters})
        errors = check_filters(plain(Issue, admin.site))
        self.assertEqual([error.id for error in errors], ["unchained.E005"] * 2)

    def test_simple_autocomplete_without_a_model(self):
        class Region(SimpleAutocompleteFilter):
            title = parameter_name = "area"
            autocomplete = RegionAutocomplete

            def queryset(self, request, queryset):
                if self.value():
                    return queryset.filter(region=self.value())

        Issue.objects.filter(title="Issue 3").update(region="SI")
        found, html = self.titles("area=SI", [Region])
        self.assertEqual((found, self.summary(html, "area")), ([3], "Slovenia"))

    def test_simple_autocomplete_permission(self):
        staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename="view_issue"))
        self.client.force_login(staff)
        self.assertNotIn('data-filter-title="avoid"', self.titles("", [NotInProject])[1])
        # An active one still filters, without telling the name.
        found, html = self.titles(f"avoid={self.project.pk}", [NotInProject])
        self.assertEqual((found, self.summary(html, "avoid")), ([1, 3], "Filtered"))
        self.assertNotIn("<u-combobox", html)
        with mock.patch.object(IssueAdmin, "list_filter", [NotInProject]):
            url = reverse("admin:tasks_issue_autocomplete", args=["list_parameter.avoid"])
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_simple_text(self):
        found, html = self.titles("ending=2&q=Issue", [Ending, Size])
        self.assertEqual((found, self.summary(html, "ending")), ([2], "2"))
        self.assertIn('name="ending" value="2"', html)
        self.assertIn('type="hidden" name="ending" value="2"', html)  # in the other filter
        self.assertIn('<a href="?q=Issue">All</a>', html)
        self.assertEqual(self.titles("ending=+", [Ending])[0], [1, 2, 3])

    def test_simple_multiple_choice(self):
        found, html = self.titles("size=1&size=3&_facets=True", [Size])
        self.assertEqual((found, self.summary(html, "size")), ([1, 3], "Small +1"))
        self.assertIn('name="size" value="3" checked>Large <small>1</small>', html)
        self.assertIn('name="size" value="2">Medium <small>1</small>', html)
        html = self.titles("_facets=True", [Size])[1]
        self.assertIn('name="size" value="1">Small <small>1</small>', html)

    def test_files_are_loaded_only_when_needed(self):
        self.assertIn("unchained/combobox.js", self.get())
        self.assertIn("unchained/combobox.css", self.get())
        self.assertNotIn("jquery", self.get())
        self.assertNotIn("combobox", self.titles("", [("due", RangeFilter)])[1])

    def test_multiple_choice(self):
        name = "priority__exact"
        found, html = self.titles(f"{name}=1&{name}=3&_facets=True")
        self.assertEqual((found, self.summary(html, "priority")), ([1, 3], "Low +1"))
        self.assertIn(f'name="{name}" value="3" checked>High <small>1</small>', html)
        self.assertIn(f'name="{name}" value="2">Medium <small>1</small>', html)
        filters = [("project", MultipleChoiceFilter)]
        found, html = self.titles(f"project__id__exact={self.other.pk}", filters)
        self.assertEqual((found, self.summary(html, "project")), ([3], "Other"))

    @override_settings(USE_THOUSAND_SEPARATOR=True)
    def test_values_are_not_localized(self):
        project = Project.objects.create(pk=12345, name="Big", team=self.team)
        html = self.titles("", [("project", MultipleChoiceFilter)])[1]
        self.assertIn(f'value="{project.pk}"', html)

    def test_range(self):
        for query, expected in (
            ("due__gte=2026-03-02", [2, 3]),
            ("due__lte=2026-03-02", [1, 2]),
            ("due__gte=2026-03-02&due__lte=2026-03-02", [2]),
            ("due__gte=&due__lte=2026-03-01", [1]),
            ("due__gte=&due__lte=", [1, 2, 3]),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.titles(query)[0], expected)
        numbers = [("priority", RangeFilter)]
        self.assertEqual(self.titles("priority__gte=2", numbers)[0], [2, 3])
        self.assertEqual(
            self.summary(self.titles("priority__gte=0", numbers)[1], "priority"), "≥ 0"
        )

    @override_settings(TIME_ZONE="Asia/Tokyo")
    def test_range_includes_the_whole_last_day(self):
        for issue, day in zip(self.issues, (1, 2, 3), strict=True):
            created = timezone.make_aware(datetime.datetime(2026, 3, day, 23, 30))
            Issue.objects.filter(pk=issue.pk).update(created=created)
        query = "created__gte=2026-03-02&created__lte=2026-03-02"
        self.assertEqual(self.titles(query, [("created", RangeFilter)])[0], [2])

    def test_invalid_values_reset_the_list(self):
        for query in (
            "due__gte=x", "due__lte=2026-02-31", "project__id__exact=x",
            "created__lte=9999-12-31", "priority__exact=x",
        ):  # fmt: skip
            with (
                self.subTest(query=query),
                mock.patch.object(
                    IssueAdmin, "list_filter", [*IssueAdmin.list_filter, ("created", RangeFilter)]
                ),
            ):
                response = self.client.get(f"{self.url}?{query}")
                self.assertRedirects(response, self.url + "?e=1")

    def test_text(self):
        found, html = self.titles("title__icontains=e+2")
        self.assertEqual((found, self.summary(html, "title")), ([2], "e 2"))
        self.assertEqual(TextFilter.lookup_type, "icontains")

    def test_forms_keep_the_other_parameters(self):
        name = "priority__exact"
        html = self.titles(f"{name}=1&{name}=3&q=Issue&o=1&p=1")[1]
        forms = dict(
            re.findall(
                r'data-filter-title="(\w+)">(?:(?!</details>).)*?(<form.*?</form>)', html, re.S
            )
        )
        forms["search"] = re.search(r'<form id="changelist-search".*?</form>', html, re.S)[0]
        for title in ("project", "due", "search"):
            hidden = re.findall(r'type="hidden" name="(\w+)" value="(\w+)"', forms[title])
            expected = [(name, "1"), (name, "3"), ("o", "1")]
            expected += [("q", "Issue")] if title != "search" else []
            self.assertCountEqual(hidden, expected)
        self.assertNotIn('type="hidden" name="priority__exact"', forms["priority"])

    def test_plain_model_admin(self):
        plain = type("Plain", (admin.ModelAdmin,), {"list_filter": [("team", AutocompleteFilter)]})(
            Project, admin.site
        )
        self.assertEqual(plain.check(), [])
        with mock.patch.dict(admin.site._registry, {Project: plain}):
            request = RequestFactory().get("/", {"team__id__exact": self.team.pk})
            request.user = self.user
            html = plain.changelist_view(request).render().content.decode()
        self.assertIn("<u-combobox", html)
        self.assertIn("unchained/combobox.js", html)
