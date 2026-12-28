import re
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory
from django.urls import reverse
from tasks.admin import (
    CommentsPanel,
    IssueAdmin,
    SummaryPanel,
)
from tasks.models import Comment, Issue, Label, Project

from unchained.admin import (
    ModelAdmin,
    Panel,
    TablePanel,
)

from .base import AdminTestCase


class PanelTests(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.issue = Issue.objects.first()
        Comment.objects.create(issue=self.issue, author=self.user, text="<b>Hi")

    def panel_url(self, name="commentspanel", pk=None):
        return reverse("admin:tasks_issue_panel", args=[pk or self.issue.pk, name])

    def login_with(self, *codenames):
        staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename__in=codenames))
        self.client.force_login(staff)

    def test_lazy_panels_are_not_in_the_page(self):
        html = self.get()
        self.assertEqual(html.count('<td class="row-toggle"><button'), 4)
        self.assertEqual(html.count('class="panels"'), 1)  # the <template>
        self.assertIn('data-panel="/admin/tasks/issue/__pk__/panels/commentspanel/"', html)
        self.assertNotIn("&lt;b&gt;Hi", html)
        columns = html.split("<thead")[1].split("</thead>")[0].count("<th ")
        self.assertIn(f'<tr class="panels"><td colspan="{columns}">', html)

    def test_view_returns_one_panel(self):
        html = self.get(self.panel_url())
        self.assertTrue(html.startswith('<section class="panel"><h3>Comments</h3>'))
        self.assertIn("<td>&lt;b&gt;Hi</td><td>boss</td>", html)
        # Its icons can't refer to the page's sprite, which may lack them.
        self.assertNotIn("<use", self.get(self.panel_url("summarypanel")))

    def test_unknown_panel_or_object(self):
        for url in (self.panel_url("nope"), self.panel_url(pk=999), self.panel_url(pk="x")):
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_eager_panels_are_in_the_page(self):
        with mock.patch.object(CommentsPanel, "lazy", False):
            html = self.get()
            self.assertEqual(html.count('<tr class="panels" hidden>'), 4)
            self.assertEqual(html.count("&lt;b&gt;Hi"), 1)
            self.assertEqual(html.count("/panels/summarypanel/"), 4)  # still lazy
            with mock.patch.object(IssueAdmin, "list_editable", ["due"]):
                self.assertEqual(self.get().count('<tr class="panels" hidden>'), 4)

    def test_open_panels_render_in_one_batch_and_can_still_collapse(self):
        with mock.patch.object(IssueAdmin, "list_panels_open", True):
            with self.assertNumQueries(7):  # six for the list, one for all comments
                html = self.get()
            self.assertEqual(html.count('<tr class="panels">'), 4)
            self.assertEqual(html.count('aria-expanded="true" aria-label="Details"'), 4)
            self.assertEqual(html.count("&lt;b&gt;Hi"), 1)
            self.assertNotIn("data-panel=", html)
            self.assertNotIn("row-toggle", self.get(self.url + "?_popup=1"))
            self.login_with("view_issue")
            html = self.get()
            self.assertIn("No description.", html)
            self.assertNotIn("&lt;b&gt;Hi", html)

    def test_not_in_popups_or_plain_lists(self):
        self.assertNotIn("row-toggle", self.get(self.url + "?_popup=1"))
        self.assertNotIn("row-toggle", self.get(reverse("admin:tasks_team_changelist")))

    def test_related_model_permission(self):
        self.login_with("view_issue")
        self.assertNotIn("commentspanel", self.get())
        self.assertEqual(self.client.get(self.panel_url()).status_code, 404)
        self.get(self.panel_url("summarypanel"))

    def test_object_permission(self):
        self.login_with("view_comment")
        self.assertEqual(self.client.get(self.panel_url()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.panel_url()).status_code, 302)

        def allowed(model_admin, request, obj=None):
            return obj is None or obj.pk != self.issue.pk

        self.client.force_login(self.user)
        with mock.patch.object(IssueAdmin, "has_view_permission", allowed):
            self.assertEqual(self.get().count('<td class="row-toggle"></td>'), 1)
            self.assertEqual(self.client.get(self.panel_url()).status_code, 403)

    def test_table_limit_and_queries(self):
        Comment.objects.bulk_create(
            Comment(issue=self.issue, author=self.user, text="More") for _ in range(30)
        )
        with self.assertNumQueries(4):  # session, user, issue, comments with their authors
            html = self.get(self.panel_url())
        self.assertEqual(html.count("<tr>"), 21)
        self.assertIn("Only the first 20", html)

    def test_eager_tables_use_one_query_for_all_rows(self):
        class LabelsPanel(TablePanel):
            related_name = "labels"
            lazy = False
            max_rows = 1

        label = Label.objects.create(name="Bug")
        for issue in Issue.objects.all():
            issue.labels.add(label, Label.objects.create(name="Copy"))
            Comment.objects.bulk_create(
                Comment(issue=issue, author=self.user, text=f"{issue.pk}/{n}") for n in range(4)
            )
        with (
            mock.patch.object(IssueAdmin, "list_panels", [CommentsPanel, LabelsPanel]),
            mock.patch.object(CommentsPanel, "lazy", False),
            mock.patch.object(CommentsPanel, "max_rows", 3),
        ):
            with self.assertNumQueries(6 + 2):  # the plain list, comments and labels
                html = self.get()
        # The limit applies to each row, and every row shows its own comments.
        self.assertEqual(html.count("Only the first 3 are"), 4)
        self.assertEqual(html.count("Only the first 1 are"), 4)
        self.assertEqual(html.count("<td>Bug</td>") + html.count(">Bug</a>"), 4)
        for row in html.split('<td class="row-toggle"><button')[1:]:
            pk = re.search(r'value="(\d+)"', row)[1]
            texts = re.findall(r"<td>(\d+)/\d</td>", row)
            self.assertGreaterEqual(len(texts), 2)
            self.assertEqual(set(texts), {pk})

    def test_table_columns_and_links(self):
        class IssuePanel(TablePanel):
            related_name = "issue_set"
            fields = ["title", "status", "blocked", "shout"]

            @admin.display(description="Loud")
            def shout(self, issue):
                return issue.title.upper()

        project_admin = type("A", (ModelAdmin,), {"list_panels": [IssuePanel]})(Project, admin.site)
        self.assertEqual(project_admin.check(), [])
        request = RequestFactory().get("/")
        request.user = self.user
        html = IssuePanel(project_admin).render(request, self.project)
        change_url = reverse("admin:tasks_issue_change", args=[self.issue.pk])
        self.assertIn(f'<a href="{change_url}">Issue done</a>', html)
        for text in ("<td>Done</td>", "<td>ISSUE DONE</td>", ">Loud</th>"):
            self.assertIn(text, html)

    def test_related_admin_scopes_both_eager_and_lazy_tables(self):
        class Labels(TablePanel):
            related_name = "labels"

        self.issue.labels.add(*(Label.objects.create(name=n) for n in ("Included", "A", "B")))
        related = admin.site.get_model_admin(Label)
        request = RequestFactory().get("/")
        request.user = self.user
        panel = Labels(admin.site.get_model_admin(Issue))
        with (
            mock.patch.object(
                related, "get_queryset", return_value=Label.objects.exclude(name="A")
            ),
            mock.patch.object(
                related, "has_view_permission", lambda r, obj=None: not obj or obj.name != "B"
            ),
        ):
            for eager in (False, True):
                with self.subTest(eager=eager), self.assertNumQueries(1):
                    if eager:
                        panel.prefetch(request, [self.issue])
                    context = panel.get_context(request, self.issue)
                    self.assertEqual(len(context["rows"]), 1)
                    self.assertIn("Included", context["rows"][0][0])

    def test_mistakes_are_reported(self):
        class NoTemplate(Panel):
            pass

        class NoRelation(TablePanel):
            related_name = "nope"

        class NoField(TablePanel):
            related_name = "comments"
            fields = ["nope"]

        for panels, expected in (
            ([NoTemplate], "unchained.E003"),
            ([NoRelation], "unchained.E003"),
            ([NoField], "unchained.E003"),
            ([str], "unchained.E002"),
            ([SummaryPanel, SummaryPanel], "unchained.E002"),
        ):
            with self.subTest(panels=panels):
                bad = type("Bad", (IssueAdmin,), {"list_panels": panels})
                self.assertEqual([e.id for e in bad(Issue, admin.site).check()], [expected])
