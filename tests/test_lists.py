import datetime
import re
from html import unescape
from unittest import mock

from django.contrib import admin
from django.contrib.admin.templatetags import admin_list
from django.contrib.admin.views.main import ChangeList
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Avg, Count, F, Sum
from django.test import RequestFactory, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.html import format_html
from tasks.admin import (
    CommentInline,
    IssueAdmin,
)
from tasks.models import Comment, Issue, Project, Team

from unchained import rows
from unchained.admin import (
    ModelAdmin,
)
from unchained.templatetags.unchained import list_totals

from .base import AdminTestCase


class GroupTests(AdminTestCase):
    def groups(self, html):
        found = re.findall(r'data-group="([^"]*)".*?<span>(\d+)</span>', html, re.S)
        return [(value, int(count)) for value, count in found]

    def test_choice_order_and_empty_groups(self):
        self.assertEqual(
            self.groups(self.get()),
            [("todo", 2), ("review", 1), ("running", 0), ("done", 1), ("reported", 0)],
        )

    def test_filtering_the_group_field_hides_empty_groups(self):
        self.assertEqual(self.groups(self.get(self.url + "?status__exact=todo")), [("todo", 2)])

    def test_counts_cover_all_pages(self):
        IssueAdmin.list_per_page, original = 1, IssueAdmin.list_per_page
        self.addCleanup(setattr, IssueAdmin, "list_per_page", original)
        self.assertEqual(self.groups(self.get()), [("todo", 2)])
        self.assertEqual(self.groups(self.get(self.url + "?p=3")), [("review", 1)])

    def test_same_named_foreign_key_groups_stay_apart(self):
        twin = Team.objects.create(name="Alpha")
        for team in (twin, self.team, twin):
            Project.objects.create(name="P", team=team)
        html = self.get(reverse("admin:tasks_project_changelist"))
        self.assertEqual(self.groups(html), [(str(self.team.pk), 2), (str(twin.pk), 2)])

    def test_foreign_key_labels_are_batched(self):
        url = reverse("admin:tasks_project_changelist")
        with CaptureQueriesContext(connection) as baseline:
            self.get(url)
        teams = Team.objects.bulk_create([Team(name=f"Team {n}") for n in range(20)])
        Project.objects.bulk_create([Project(name="P", team=team) for team in teams])
        with self.assertNumQueries(len(baseline)):
            self.assertEqual(len(self.groups(self.get(url))), 21)

    def test_add_link_prefills_group(self):
        self.assertIn("/admin/tasks/issue/add/?status=review", self.get())

    def test_sorting_applies_within_groups(self):
        html = self.get(self.url + "?o=-1")
        self.assertEqual([g[0] for g in self.groups(html)][:2], ["todo", "review"])

    def test_invalid_group_field_is_reported(self):
        class Bad(IssueAdmin):
            list_group_by = "nope"

        ids = [error.id for error in Bad(Issue, admin.site).check()]
        self.assertIn("unchained.E001", ids)

    def test_checkbox_matches_django(self):
        model_admin = admin.site._registry[Issue]
        for title in ("Plain", """<b> & "quotes" 'n {braces}"""):
            issue = Issue(pk=1234, title=title)
            self.assertEqual(
                model_admin.action_checkbox(issue),
                admin.ModelAdmin.action_checkbox(model_admin, issue),
            )

    def test_action_on_selection(self):
        pks = list(Issue.objects.filter(status="todo").values_list("pk", flat=True))
        data = {"action": "delete_selected", "_selected_action": pks, "index": 0, "post": "yes"}
        self.client.post(self.url, data)
        self.assertEqual(Issue.objects.count(), 2)

    def test_grouping_adds_no_queries(self):
        # Session, user, one filter's choices, the group counts, the rows and list_totals.
        # Django itself counts the filtered and the unfiltered list.
        with self.assertNumQueries(6):
            self.get()
        Issue.objects.bulk_create(
            Issue(title="More", project=self.project, assignee=self.user) for _ in range(60)
        )
        with self.assertNumQueries(6):
            self.get()

    def test_foreign_key_groups_use_the_related_admin_icon(self):
        html = self.get(reverse("admin:tasks_project_changelist"))
        self.assertIn("🚀", html.split('id="result_list"')[1])


class TotalsTests(AdminTestCase):
    def patch(self, **attrs):
        for name, value in attrs.items():
            patcher = mock.patch.object(IssueAdmin, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def totals(self, query=""):
        html = self.get(self.url + query)
        return dict(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", html))

    def annotate(self):
        """A slow column: an aggregate that the list can also be sorted by."""
        self.patch(
            get_queryset=lambda admin, request: Issue.objects.annotate(slow=Count("comments")),
            ordering=["-slow"],
        )

    def test_cover_all_pages_and_follow_filters_and_search(self):
        self.patch(list_totals={"All issues": Count("pk")}, list_per_page=1)
        self.assertEqual(self.totals(), {"All issues": "4"})
        self.assertEqual(self.totals("?p=2"), {"All issues": "4"})
        self.assertEqual(self.totals("?status__exact=todo"), {"All issues": "2"})
        self.assertEqual(self.totals("?q=review"), {"All issues": "1"})

    def test_numbers_are_formatted(self):
        Issue.objects.filter(status="done").update(priority=3)
        self.patch(
            list_totals={"Average": Avg("priority") / 3, "Sum": Sum("priority") * 1000},
        )
        self.assertEqual(self.totals(), {"Average": "0.75", "Sum": "9,000"})
        self.assertEqual(self.totals("?q=nothing"), {"Average": "-", "Sum": "-"})

    def test_annotations_of_the_list_can_be_used(self):
        Comment.objects.create(issue=Issue.objects.first(), author=self.user, text="Hi")
        self.annotate()
        self.patch(list_totals={"Comments": Sum("slow"), "Issues": Count("pk")})
        self.assertEqual(self.totals(), {"Comments": "1", "Issues": "4"})

    def test_own_queryset_is_filtered_and_leaves_out_annotations(self):
        self.annotate()
        self.patch(
            list_totals={"Priorities": Sum("priority")},
            get_list_totals_queryset=lambda admin, request: Issue.objects.exclude(status="review"),
        )
        self.assertEqual(self.totals(), {"Priorities": "6"})
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.totals("?status__exact=todo&q=issue"), {"Priorities": "4"})
        (sql,) = [q["sql"] for q in queries if "list_total_0" in q["sql"]]
        self.assertNotIn("tasks_comment", sql)
        self.assertNotIn("(SELECT", sql)
        # The list itself still shows every row.
        self.assertIn("Issue review", self.get())

    def test_values_can_be_computed(self):
        def get_list_totals(model_admin, request, queryset):
            return {"Shown": format_html("<b>{}</b>", queryset.count()), "Raw": "<i>"}

        self.patch(list_totals={}, get_list_totals=get_list_totals)
        self.assertEqual(
            self.totals("?status__exact=todo"), {"Shown": "<b>2</b>", "Raw": "&lt;i&gt;"}
        )

    def test_change_lists_without_totals_support(self):
        def get_list_totals(model_admin, request, queryset):
            raise AssertionError("not called")

        self.patch(get_list_totals=get_list_totals, get_changelist=lambda *args: ChangeList)
        self.assertEqual(self.totals(), {})
        plain = type("Plain", (admin.ModelAdmin,), {"get_list_totals": get_list_totals})
        request = RequestFactory().get("/")
        request.user = self.user
        cl = plain(Team, admin.site).get_changelist_instance(request)
        self.assertEqual(list_totals({"request": request}, cl), [])

    def test_lazy(self):
        self.patch(list_totals={"All issues": Count("pk")}, list_totals_lazy=True)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.totals("?status__exact=todo"), {"All issues": "…"})
        self.assertFalse([q for q in queries if "list_total_0" in q["sql"]])
        self.assertIn('hx-get="?status__exact=todo"', self.get(self.url + "?status__exact=todo"))
        self.assertNotIn('class="totals"', self.get(self.url + "?_popup=1"))
        headers = {"X-Unchained": "totals"}
        self.assertEqual(
            self.get(self.url + "?status__exact=todo", headers=headers),
            '<dl class="totals"><div><dt>All issues</dt><dd>2</dd></div></dl>\n',
        )
        response = self.client.get(self.url + "?nope=1", headers=headers)
        self.assertEqual(response.status_code, 400)
        self.client.force_login(get_user_model().objects.create_user("clerk", is_staff=True))
        self.assertEqual(self.client.get(self.url, headers=headers).status_code, 403)

    def test_absent_without_totals_and_in_popups(self):
        self.assertNotIn('class="totals"', self.get(self.url + "?_popup=1"))
        self.assertNotIn('class="totals"', self.get(reverse("admin:tasks_team_changelist")))
        self.patch(list_totals={})
        with self.assertNumQueries(5):
            self.assertNotIn('class="totals"', self.get())

    def test_invalid_totals_are_reported(self):
        for value in (["amount"], {"Sum": "amount"}, {"Sum": F("priority")}):
            with self.subTest(value=value):
                self.patch(list_totals=value)
                ids = [error.id for error in IssueAdmin(Issue, admin.site).check()]
                self.assertIn("unchained.E006", ids)


class ListViewTests(AdminTestCase):
    def patch(self, views):
        patcher = mock.patch.object(IssueAdmin, "list_views", views)
        patcher.start()
        self.addCleanup(patcher.stop)

    def links(self, query=""):
        """{label: url} and the label of the selected view."""
        nav = re.search(r'<nav class="list-views".*?</nav>', self.get(self.url + query), re.S)
        found = re.findall(r'<a href="(.*?)"( aria-current="true")?>(.*?)</a>', nav[0])
        (active,) = [label for _url, current, label in found if current]
        return {label: unescape(url) for url, _current, label in found}, active

    def test_links_filter_the_list(self):
        Issue.objects.filter(status="done").update(
            assignee=self.user, blocked=True, due=datetime.date(2020, 1, 1)
        )
        self.patch(
            {
                "Mine": lambda request: {"assignee__id__exact": request.user.pk},
                "Open": {"status__exact": ["todo", "review"]},
                "Blocked": {"blocked__exact": True},
                "Late": {"due__lt": datetime.date(2020, 1, 2)},
                "Unassigned": {"assignee__isnull": True},
                "Assigned": {"assignee__isnull": False},
                "Search": {"q": "review"},
                "Hidden": lambda request: None,
            }
        )
        urls, active = self.links()
        self.assertEqual(active, "All")
        counts = {}
        for label, url in urls.items():
            self.assertEqual(self.links(url)[1], label)
            counts[label] = self.client.get(self.url + url).context["cl"].result_count
        self.assertEqual(
            counts,
            {
                "All": 4,
                "Mine": 1,
                "Open": 3,
                "Blocked": 1,
                "Late": 1,
                "Unassigned": 3,
                "Assigned": 1,
                "Search": 1,
            },
        )

    def test_selected_view(self):
        self.patch(
            {
                "Todo": {"status__exact": "todo"},
                "Todo by title": {"status__exact": "todo", "o": "1"},
                "Urgent todo": {"status__exact": "todo", "priority__exact": 4},
                "By title": {"o": "1"},
            }
        )
        for query, label in {
            "?p=1": "All",
            "?status__exact=done": "All",
            "?status__exact=todo&status__exact=done": "All",
            "?status__exact=todo&q=x": "Todo",
            "?status__exact=todo&o=-2": "Todo",
            "?status__exact=todo&o=1": "Todo by title",
            "?priority__exact=4&status__exact=todo&o=1": "Urgent todo",
            "?o=1": "By title",
            "?o=2": "All",
        }.items():
            with self.subTest(query=query):
                self.assertEqual(self.links(query)[1], label)

    def test_labels_are_escaped(self):
        self.patch({"<b>": {"q": '"&'}})
        self.assertEqual(self.links()[0]["&lt;b&gt;"], "?q=%22%26")

    def test_absent_without_views_and_in_popups(self):
        self.assertNotIn("list-views", self.get(self.url + "?_popup=1"))
        self.assertNotIn("list-views", self.get(reverse("admin:tasks_team_changelist")))
        self.patch({})
        self.assertNotIn("list-views", self.get())

    def test_adds_no_queries(self):
        self.get()  # content types are cached
        with CaptureQueriesContext(connection) as with_views:
            self.get()
        self.patch({})
        with self.assertNumQueries(len(with_views)):
            self.get()

    def test_mistakes_are_reported(self):
        for value in (["status"], {"Todo": "?status__exact=todo"}):
            with self.subTest(value=value):
                self.patch(value)
                ids = [error.id for error in IssueAdmin(Issue, admin.site).check()]
                self.assertIn("unchained.E009", ids)


class PagingTests(AdminTestCase):
    """Pages are read group by group; they must match slices of the fully sorted list."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # "running" stays empty; "legacy" and "" aren't among the choices.
        statuses = ["reported", "todo", "legacy", "done", "", "review", "done"]
        Issue.objects.bulk_create(
            Issue(title=f"T{n % 5}", status=statuses[n % 7], blocked=n % 3 == 0) for n in range(40)
        )

    def change_list(self, query, per_page):
        request = RequestFactory().get(self.url + query)
        request.user = self.user
        with mock.patch.object(IssueAdmin, "list_per_page", per_page):
            return admin.site._registry[Issue].get_changelist_instance(request)

    def test_pages_match_the_sorted_list(self):
        for query in ("?", "?o=1", "?o=-6.1&", "?q=T1", "?blocked=1", "?status__exact=done"):
            everything = [i.pk for i in self.change_list(query, 1000).result_list]
            self.assertEqual(len(everything), len(set(everything)))
            for per_page in (1, 3, 7, 50):
                pages = range(0, len(everything), per_page)
                for number, start in enumerate(pages, 1):
                    with self.subTest(query=query, per_page=per_page, page=number):
                        cl = self.change_list(f"{query}&p={number}", per_page)
                        self.assertEqual(cl.result_count, len(everything))
                        self.assertEqual(
                            [i.pk for i in cl.result_list], everything[start : start + per_page]
                        )

    def test_page_within_one_group_is_not_sorted_by_the_rank(self):
        self.assertNotIn("CASE", str(self.change_list("?", 2).result_list.query))
        self.assertIn("CASE", str(self.change_list("?", 20).result_list.query))

    def test_custom_paginator_is_left_alone(self):
        class ListPaginator(Paginator):
            def page(self, number):
                page = super().page(number)
                page.object_list = list(page.object_list)
                return page

        with mock.patch.object(IssueAdmin, "paginator", ListPaginator):
            self.assertEqual(len(self.change_list("?p=2", 5).result_list), 5)

    def test_uncounted_pages_match_the_sorted_list(self):
        for group_by in ("status", "blocked", "assignee", None):
            for query in ("?", "?o=1", "?q=T1", "?status__exact=done", "?q=nothing"):
                with mock.patch.object(IssueAdmin, "list_group_by", group_by):
                    everything = [i.pk for i in self.change_list(query, 1000).result_list]
                    for per_page in (1, 3, 8, 40, 50):
                        for start in range(0, len(everything) or 1, per_page):
                            page = start // per_page + 1
                            with (
                                self.subTest(by=group_by, q=query, per_page=per_page, page=page),
                                mock.patch.object(IssueAdmin, "list_count", False),
                            ):
                                cl = self.change_list(f"{query}&p={page}", per_page)
                                end = start + per_page
                                self.assertEqual(
                                    [i.pk for i in cl.result_list], everything[start:end]
                                )
                                more = len(everything) > end
                                self.assertEqual(cl.more_than, end if more else None)
                                self.assertEqual(
                                    cl.result_count, end + 1 if more else len(everything)
                                )
                                self.assertEqual(cl.multi_page, len(everything) > per_page)

    def uncounted(self, query="", per_page=5, **attrs):
        """The HTML and the SQL of a page of the list."""
        attrs = {"list_count": False, "list_per_page": per_page, "list_totals": {}} | attrs
        with (
            mock.patch.multiple(IssueAdmin, sidebar_badge=lambda self, request: None, **attrs),
            CaptureQueriesContext(connection) as queries,
        ):
            html = self.get(self.url + query)
        return html, [q["sql"] for q in queries if 'FROM "tasks_issue"' in q["sql"]]

    def test_uncounted_list_runs_no_count(self):
        for group_by in ("status", "blocked", "assignee", None):
            with self.subTest(group_by=group_by):
                html, queries = self.uncounted(list_group_by=group_by)
                self.assertFalse([sql for sql in queries if "COUNT(" in sql or "CASE" in sql])
                self.assertIn("5+ issues", html)
                self.assertIn('data-total="All"', html)
                self.assertRegex(html, r"data-select-across hidden>Select all<")
                self.assertNotIn("Show all<", html)
                self.assertNotRegex(html, r'<tr class="group">.*?<span>\d+</span></button>')

    def test_count_is_optional_and_only_offered_while_unknown(self):
        html, queries = self.uncounted(list_count="on_demand")
        self.assertIn("5+ issues</button>", html)
        self.assertFalse(any("COUNT(" in sql for sql in queries))
        self.assertNotIn("data-count ", self.uncounted("?p=9", list_count="on_demand")[0])
        self.assertNotIn("data-count ", self.uncounted()[0])

    @mock.patch.object(IssueAdmin, "list_count", "on_demand")
    def test_count_only_queries_the_filtered_rows_once(self):
        headers = {"X-Unchained": "count"}
        visible = Issue.objects.exclude(blocked=True)
        expected = visible.filter(status="todo", title__icontains="T").count()
        with (
            mock.patch.object(IssueAdmin, "get_queryset", return_value=visible),
            CaptureQueriesContext(connection) as queries,
        ):
            response = self.client.get(self.url + "?status__exact=todo&q=T&p=2", headers=headers)
        self.assertEqual(response.json(), {"count": expected, "label": f"{expected} issues"})
        sql = [q["sql"] for q in queries if 'FROM "tasks_issue"' in q["sql"]]
        self.assertEqual(len(sql), 1)
        self.assertIn("COUNT(", sql[0])
        self.assertNotIn("GROUP BY", sql[0])
        self.assertEqual(
            self.client.get(self.url + "?bad__field=a", headers=headers).status_code, 400
        )
        self.client.force_login(get_user_model().objects.create_user("staff", is_staff=True))
        self.assertEqual(self.client.get(self.url, headers=headers).status_code, 403)

    def test_uncounted_page_links(self):
        def pages(query):
            nav = self.uncounted(query)[0].split('<nav class="paginator"')[1].split("</nav>")[0]
            return re.findall(r">(\d+)</(?:a|span)>", nav)

        self.assertEqual(pages(""), ["1", "2"])
        self.assertEqual(pages("?p=3"), ["1", "2", "3", "4"])
        self.assertEqual(pages("?p=9"), [str(n) for n in range(1, 10)])
        self.assertIn("44 issues", self.uncounted("?p=9")[0])

    def test_uncounted_list_on_one_page_shows_counts(self):
        html, _ = self.uncounted(per_page=50)
        self.assertIn(">44 issues<", html)
        self.assertRegex(html, r'<tr class="group">.*?<span>\d+</span></button>')
        self.assertNotIn('<nav class="paginator"', html)

    def test_uncounted_page_out_of_range(self):
        with mock.patch.multiple(IssueAdmin, list_count=False, list_per_page=5):
            for page in ("0", "-1", "10"):
                self.assertRedirects(self.client.get(f"{self.url}?p={page}"), self.url + "?e=1")

    def test_uncounted_editable_list(self):
        html, _ = self.uncounted("?p=2", list_editable=["blocked"])
        self.assertIn('name="form-TOTAL_FORMS" value="5"', html)
        self.assertIn('name="_save"', html)

    def test_uncounted_editable_rows_stay_aligned_on_validation_and_save(self):
        first, second = Issue.objects.order_by("-pk")[:2]
        with mock.patch.multiple(
            IssueAdmin,
            list_editable=["due"],
            list_display=["title", "due"],
            list_group_by=None,
            list_per_page=2,
            list_count=False,
        ):
            data = {
                "form-TOTAL_FORMS": 2,
                "form-INITIAL_FORMS": 2,
                "form-0-id": first.pk,
                "form-1-id": second.pk,
                "form-0-due": "invalid",
                "form-1-due": "",
                "_save": "Save",
            }
            html = self.client.post(self.url, data).content.decode()
            self.assertIn(f'name="form-0-id" value="{first.pk}"', html)
            data["form-0-due"] = "2026-03-04"
            self.assertEqual(self.client.post(self.url, data).status_code, 302)
        first.refresh_from_db()
        self.assertEqual(first.due, datetime.date(2026, 3, 4))

    def test_uncounted_select_all_reaches_every_page(self):
        with mock.patch.multiple(IssueAdmin, list_count=False, list_per_page=5):
            pk = Issue.objects.first().pk
            data = {"action": "mark_done", "select_across": 1, "index": 0, "_selected_action": pk}
            self.client.post(self.url, data)
        self.assertFalse(Issue.objects.exclude(status="done").exists())


class RowTests(AdminTestCase):
    """rows.py must produce exactly what Django's items_for_result does."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.request = RequestFactory().get("/admin/tasks/issue/?blocked__exact=0&q=%26")
        cls.request.user = cls.user
        Issue.objects.create(
            title="<b>&\"'",
            description="  padded\n",
            priority=4,
            due=datetime.date(2026, 2, 3),
            remind_at=timezone.now(),
            project=Project.objects.create(name="<i>", team=cls.team),
            assignee=cls.user,
        )
        Issue.objects.create(title="   ", status="legacy", priority=9, blocked=True)

    def check(self, base, **attrs):
        def missing(obj):
            raise Issue.DoesNotExist

        @admin.display(boolean=True)
        def flag(self, obj):
            return obj.blocked or None

        @admin.display(empty_value="<none>")
        def nothing(self, obj):
            return " "

        columns = [
            "title", "id", "__str__", "status", "priority", "project", "project_id",
            "project__name", "project__team", "assignee", "due", "remind_at", "created",
            "blocked", "description", "get_status_display", "pk", "flag", "nothing", "html",
            "listed", missing, lambda obj: obj.due, lambda obj: obj.pk * 1000,
        ]  # fmt: skip
        attrs = {
            "list_display": columns,
            "flag": flag,
            "nothing": nothing,
            "html": lambda self, obj: format_html("<em>{}</em>", obj.title),
            "listed": lambda self, obj: [obj.title, 1],
            **attrs,
        }
        model_admin = type("TestAdmin", (base,), attrs)(Issue, admin.site)
        cl = model_admin.get_changelist_instance(self.request)
        cl.formset = None
        cl.preserved_filters = "_changelist_filters=a%3D1%26b%3D2"
        cl.result_list = list(Issue.objects.order_by("pk"))
        self.assertEqual(len(cl.result_list), 6)
        expected, actual = list(admin_list.results(cl)), rows.results(cl)
        for expected_row, row in zip(expected, actual, strict=True):
            self.assertEqual(list(expected_row), list(row))
            self.assertTrue(all(hasattr(cell, "__html__") for cell in row))
        return cl

    def test_matches_django(self):
        for base in (admin.ModelAdmin, ModelAdmin):
            for links in ((), None, ["due", "__str__"], ["nothing"], ["project__name"]):
                with self.subTest(base=base, links=links):
                    self.check(base, list_display_links=links)

    @override_settings(USE_THOUSAND_SEPARATOR=True)
    def test_matches_django_when_localized(self):
        with translation.override("de"):
            self.check(ModelAdmin, empty_value_display="<leer>")

    def test_common_columns_do_not_use_django(self):
        Issue.objects.filter(priority=9).update(priority=1)
        with mock.patch.object(rows, "items_for_result", side_effect=AssertionError):
            self.get()
            self.get(reverse("admin:auth_user_changelist"))

    def test_custom_checkbox_is_used(self):
        cl = self.check(ModelAdmin, action_checkbox=lambda self, obj: "custom")
        self.assertIn("custom", rows.results(cl)[0][0])

    def test_links_with_unusual_primary_keys(self):
        cl = self.check(ModelAdmin)
        link = rows._link_renderer(cl)
        for pk in (7, "a_b", "x/y z", "é", "<&>", "unchainedpk"):
            obj = Issue(pk=pk)
            url = admin_list.add_preserved_filters(
                {"preserved_filters": cl.preserved_filters, "opts": cl.opts}, cl.url_for_result(obj)
            )
            self.assertEqual(link(obj), str(format_html("{}", url)))


class QueryTests(AdminTestCase):
    def count(self, url):
        with CaptureQueriesContext(connection) as queries:
            html = self.get(url)
        return len(queries), html

    def test_inline_choices_are_fetched_once(self):
        for autocomplete_fields in ([], ["author"]):
            with (
                self.subTest(autocomplete_fields=autocomplete_fields),
                mock.patch.object(CommentInline, "autocomplete_fields", autocomplete_fields),
            ):
                Comment.objects.all().delete()
                self.check_inline_queries()

    def check_inline_queries(self):
        issue = Issue.objects.first()
        url = reverse("admin:tasks_issue_change", args=[issue.pk])
        Comment.objects.create(issue=issue, author=self.user, text="Hi")
        before, _ = self.count(url)
        Comment.objects.bulk_create(
            Comment(issue=issue, author=self.user, text="Hi") for _ in range(10)
        )
        after, html = self.count(url)
        self.assertEqual(before, after)
        self.assertEqual(html.count(f'<option value="{self.user.pk}" selected>boss'), 11)

    def test_editable_list_choices_are_fetched_once(self):
        with (
            mock.patch.object(IssueAdmin, "list_editable", ["assignee"]),
            mock.patch.object(IssueAdmin, "autocomplete_fields", []),
        ):
            before, _ = self.count(self.url)
            Issue.objects.bulk_create(Issue(title="More") for _ in range(20))
            self.assertEqual(self.count(self.url)[0], before)

    def test_forms_can_still_narrow_choices(self):
        model_admin = admin.site._registry[Issue]
        request = RequestFactory().get("/")
        request.user = self.user
        form_class = model_admin.get_form(request)
        all_users, no_users, one_user = form_class(), form_class(), form_class()
        other = get_user_model().objects.create_user("other")
        one_user.fields["assignee"].queryset = get_user_model().objects.filter(pk=other.pk)
        no_users.fields["assignee"].queryset = get_user_model().objects.none()
        labels = [
            [str(label) for _value, label in form.fields["assignee"].choices][1:]
            for form in (all_users, one_user, no_users)
        ]
        self.assertEqual(labels, [["boss", "other"], ["other"], []])

    def test_facets_do_not_rebuild_filters(self):
        Team.objects.create(name="Beta")  # a filter with a single choice isn't shown
        plain, _ = self.count(self.url)
        facets, html = self.count(self.url + "?_facets=True")
        # One query for each filter with counts: status, priority and team.
        self.assertEqual(facets - plain, 3)
        self.assertIn("Todo (2)", html)
