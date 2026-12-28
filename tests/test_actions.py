from unittest import mock, skipUnless

from django import forms
from django.contrib import admin
from django.contrib.admin.helpers import ActionForm
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from tasks.admin import (
    IssueAdmin,
    TeamAdmin,
)
from tasks.models import Issue

from unchained import checks
from unchained.admin import (
    ActionLocation,
    DialogForm,
    action,
)
from unchained.compat import NATIVE_ACTIONS

from .base import AdminTestCase


class ReasonForm(DialogForm):
    reason = forms.CharField()

    def clean_reason(self):
        if self.cleaned_data["reason"] == "bad":
            raise forms.ValidationError(f"{self.request.user} {self.queryset.count()}")
        return self.cleaned_data["reason"]


class ActionTests(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.issue = Issue.objects.filter(status="todo").first()
        self.done = Issue.objects.get(status="done")
        self.form_url = reverse("admin:tasks_issue_change", args=[self.issue.pk])

    def menu(self, obj):
        return self.client.get(reverse("admin:tasks_issue_row_actions", args=[obj.pk]))

    def post_row(self, name, obj, headers=None, **data):
        data = {"ROW-action": name, "_selected_action": obj.pk, **data}
        return self.client.post(self.url + "?status=todo", data, headers=headers)

    def staff(self, *codenames):
        staff, _ = get_user_model().objects.get_or_create(username="staff", is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename__in=codenames))
        self.client.force_login(staff)

    def test_row_menu_follows_object_permissions(self):
        html = self.menu(self.issue).content.decode()
        self.assertIn('value="mark_done"', html)
        self.assertNotIn("<use", html)  # the page's sprite may lack its icons
        html = self.menu(self.done).content.decode()
        self.assertNotIn('value="mark_done"', html)
        self.assertIn('value="assign" data-dialog', html)
        for pk in (999, "x"):
            url = reverse("admin:tasks_issue_row_actions", args=[pk])
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_row_buttons(self):
        cell = '<td class="row-actions"><button'
        html = self.get()
        self.assertEqual(html.count(cell), 4)
        # Their icons are in the CSS.
        self.assertNotRegex(html, r'<td class="row-(actions|toggle)"><button[^>]*><svg')
        self.assertNotIn(cell, self.get(self.url + "?_popup=1"))
        with mock.patch.object(IssueAdmin, "list_editable", ["due"]):
            self.assertEqual(self.get().count(cell), 4)
        self.staff("view_issue")
        self.assertNotIn(cell, self.get())
        self.assertEqual(self.post_row("mark_done", self.issue).status_code, 302)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, "todo")

    def test_links_resolve_lazily_and_respect_object_permissions(self):
        calls = []

        @action(location=["row", "form"], link=True, new_tab=True, permissions=["finish"])
        def report(model_admin, request, obj):
            calls.append(obj.pk)
            return f"/reports/{obj.pk}/?a=1&b=2"

        with mock.patch.object(IssueAdmin, "actions", [report]):
            self.assertIn('class="row-actions"', self.get())
            self.assertEqual(calls, [])
            for html in (self.menu(self.issue).content.decode(), self.get(self.form_url)):
                self.assertIn(f'href="/reports/{self.issue.pk}/?a=1&amp;b=2"', html)
                self.assertIn('target="_blank" rel="noopener noreferrer"', html)
                self.assertNotIn('value="report"', html)
            self.assertNotContains(self.menu(self.done), "/reports/")
            self.assertEqual(self.post_row("report", self.issue).status_code, 403)
            self.assertEqual(calls, [self.issue.pk, self.issue.pk])

    def test_list_links_can_be_omitted_and_mix_with_actions(self):
        @action(location="list", link=True, description="Open reports")
        def reports(model_admin, request, obj):
            self.assertIsNone(obj)
            return request.GET.get("q")

        with mock.patch.object(IssueAdmin, "actions", ["unblock", reports]):
            self.assertNotIn("Open reports", self.get())
            self.assertNotIn("Open reports", self.get(self.url + "?q=javascript:noop"))
            html = self.get(self.url + "?q=https://example.com/")
            self.assertIn('<a href="https://example.com/" class="button not-phone">', html)
            self.assertIn('name="LIST-action" value="unblock"', html)

    def test_incompatible_link_options(self):
        with self.assertRaises(ValueError):
            action(link=True)
        with self.assertRaises(ValueError):
            action(location="row", link=True, confirm=True)
        with self.assertRaises(ValueError):
            action(location="list", new_tab=True)

    def test_panels_span_the_menu_column(self):
        html = self.get()
        columns = html.split("<thead")[1].split("</thead>")[0].count("<th ")
        self.assertIn(f'<tr class="panels"><td colspan="{columns}">', html)

    def test_running_a_row_action(self):
        response = self.post_row("mark_done", self.issue)
        self.assertRedirects(response, self.url + "?status=todo")
        self.assertEqual(Issue.objects.filter(status="done").count(), 2)
        self.assertEqual(self.post_row("mark_done", self.done).status_code, 403)
        # Only actions for rows run, and only on what the user may see.
        self.assertEqual(self.post_row("delete_selected", self.issue).status_code, 302)
        self.assertEqual(Issue.objects.count(), 4)
        data = {"ROW-action": "mark_done", "_selected_action": 999}
        self.assertEqual(self.client.post(self.url, data).status_code, 404)
        self.client.logout()
        self.assertIn("/login/", self.post_row("mark_done", self.issue).url)

    def test_change_form_buttons(self):
        html = self.get(self.form_url)
        self.assertIn('name="CHANGE_FORM-action" value="mark_done"', html)
        self.assertNotIn('<select name="CHANGE_FORM-action"', html)
        url = reverse("admin:tasks_issue_change", args=[self.done.pk])
        self.assertNotIn('value="mark_done"', self.get(url))
        self.assertNotIn("topbar-actions", self.get(reverse("admin:tasks_issue_add")))

        def post(obj):
            url = reverse("admin:tasks_issue_change", args=[obj.pk])
            data = {"CHANGE_FORM-action": "mark_done", "_selected_action": obj.pk}
            return self.client.post(url, data).status_code

        self.assertEqual(post(self.issue), 302)
        self.assertEqual(post(self.done), 403)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.status, "done")

    def test_row_actions_need_exactly_one_selection(self):
        ids = list(Issue.objects.filter(status="todo").values_list("pk", flat=True))
        for data in ({"_selected_action": ids}, {"ROW-select_across": 1}):
            with self.subTest(data=data):
                self.assertEqual(self.post_row("mark_done", self.issue, **data).status_code, 400)
        self.assertEqual(Issue.objects.filter(status="todo").count(), 2)

    def test_saved_view_limits_list_action_even_without_related_permissions(self):
        self.staff("change_issue")
        staff = get_user_model().objects.get(username="staff")
        Issue.objects.update(blocked=True)
        Issue.objects.filter(pk=self.issue.pk).update(assignee=staff)
        mine = f"{self.url}?assignee__id__exact={staff.pk}"
        page = self.client.get(mine)
        self.assertEqual(list(page.context["cl"].result_list), [self.issue])
        self.assertContains(page, 'aria-current="true">Mine')
        self.assertNotContains(page, 'id="filter-assignee__id__exact"')
        other = self.client.get(self.url + "?assignee__isnull=1")
        self.assertEqual(other.context["cl"].result_count, 3)
        data = {"LIST-action": "unblock", "LIST-select_across": 1, "_confirm": 1}
        self.assertRedirects(self.client.post(mine, data), mine)
        self.assertEqual(list(Issue.objects.filter(blocked=False)), [self.issue])

    @skipUnless(NATIVE_ACTIONS, "Django 6.1 added these")
    def test_plain_django_actions_are_buttons_on_the_change_form(self):
        @admin.action(description="Ping %(verbose_name)s", location=ActionLocation.CHANGE_FORM)
        def ping(model_admin, request, queryset):
            queryset.update(name="Pinged")

        url = reverse("admin:tasks_team_change", args=[self.team.pk])
        with mock.patch.object(TeamAdmin, "actions", [ping]):
            self.assertIn("Ping team</button>", self.get(url))
            self.client.post(url, {"CHANGE_FORM-action": "ping", "_selected_action": self.team.pk})
        self.team.refresh_from_db()
        self.assertEqual(self.team.name, "Pinged")

    def test_action_form_with_own_fields_is_kept(self):
        class OwnForm(ActionForm):
            note = forms.CharField()

        with mock.patch.object(IssueAdmin, "action_form", OwnForm):
            html = self.get(self.form_url)
        self.assertIn('<select name="CHANGE_FORM-action"', html)
        self.assertNotIn('value="mark_done" class="button', html)
        self.assertIn('name="CHANGE_FORM-note"', html)

        def note(model_admin, request, queryset):
            queryset.update(title=request.POST["CHANGE_FORM-note"])

        data = {"CHANGE_FORM-action": "note", "_selected_action": self.issue.pk}
        with mock.patch.multiple(
            IssueAdmin, action_form=OwnForm, actions=[action(note, location="form")]
        ):
            self.client.post(self.form_url, data)  # the note is required
            self.issue.refresh_from_db()
            self.assertEqual(self.issue.title, "Issue todo")
            self.client.post(self.form_url, {**data, "CHANGE_FORM-note": "Noted"})
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.title, "Noted")

    def test_render_change_form_takes_positional_arguments(self):
        def render(model_admin, request, context, add=False, change=False, form_url="", obj=None):
            return super(IssueAdmin, model_admin).render_change_form(
                request, context, add, change, form_url, obj
            )

        with mock.patch.object(IssueAdmin, "render_change_form", render, create=True):
            self.assertIn('value="mark_done"', self.get(self.form_url))

    def test_change_form_action_requests(self):
        def post(status, **data):
            data = {"CHANGE_FORM-action": "mark_done", "_selected_action": self.issue.pk, **data}
            self.assertEqual(self.client.post(self.form_url, data).status_code, status)
            self.issue.refresh_from_db()

        post(400, _selected_action=self.done.pk)
        post(400, _selected_action=[self.issue.pk, self.done.pk])
        post(200, _save="Save")  # saves the form, which has errors
        post(302, **{"CHANGE_FORM-action": "unblock"})  # an action of the list
        self.assertEqual(self.issue.status, "todo")
        self.staff("view_issue")
        post(403)  # not available to them
        self.assertEqual(self.issue.status, "todo")
        self.staff()
        post(403)

    def test_get_actions_without_a_location(self):
        def get_actions(model_admin, request):
            return super(IssueAdmin, model_admin).get_actions(request)

        with mock.patch.object(IssueAdmin, "get_actions", get_actions):
            html = self.get()
            self.assertIn('data-dialogs="assign"', html)
            self.assertNotIn('class="row-actions"', html)
            self.assertNotIn("topbar-actions", self.get(self.form_url))
            self.assertNotIn("mark_done", self.menu(self.issue).content.decode())
            found = checks.check_action_locations(None)
            self.assertEqual({w.id for w in found}, {"unchained.W004"})
        self.assertEqual(checks.check_action_locations(None), [])

    def test_plural_description(self):
        @action(description="Ping %(verbose_name)s", description_plural="Ping them")
        def ping(model_admin, request, queryset):
            pass

        with mock.patch.object(IssueAdmin, "actions", [ping]):
            self.assertIn("Ping them</option>", self.get())

    def test_list_action_gets_the_filtered_rows(self):
        Issue.objects.update(blocked=True)
        self.assertIn('name="LIST-action" value="unblock"', self.get())
        data = {"LIST-action": "unblock", "LIST-select_across": 1}
        url = self.url + "?status=todo"
        self.assertContains(self.client.post(url, data), "Every blocked issue")
        self.assertEqual(Issue.objects.filter(blocked=True).count(), 4)
        self.assertRedirects(self.client.post(url, {**data, "_confirm": 1}), url)
        self.assertEqual(Issue.objects.filter(blocked=True).count(), 2)
        response = self.client.post(self.url + "?nope__x=1", {**data, "_confirm": 1})
        self.assertRedirects(response, self.url + "?e=1")
        self.assertEqual(Issue.objects.filter(blocked=True).count(), 2)

    def test_dialog_steps(self):
        opened = {"X-Unchained-Dialog": "open"}
        response = self.post_row("assign", self.issue, opened)
        html = response.content.decode()
        self.assertTrue(html.startswith("<form"))
        self.assertIn(str(self.issue), html)
        self.assertIn('name="ROW-action" value="assign"', html)
        self.assertNotIn("errorlist", html)

        validate = {"X-Unchained-Dialog": "validate"}
        response = self.post_row("assign", self.issue, validate, _confirm=1)
        self.assertContains(response, "errorlist")
        data = {"_confirm": 1, "dialog-assignee": self.user.pk, "dialog-comment": "Hi"}
        self.assertEqual(self.post_row("assign", self.issue, validate, **data).status_code, 204)
        self.issue.refresh_from_db()
        self.assertIsNone(self.issue.assignee)  # nothing ran yet
        self.assertEqual(self.post_row("assign", self.issue, **data).status_code, 302)
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.assignee, self.user)
        self.assertEqual(self.issue.comments.get().text, "Hi")

    def test_dialog_as_a_page_keeps_the_selection(self):
        data = {"action": "assign", "index": 0, "_selected_action": [self.issue.pk, self.done.pk]}
        html = self.client.post(self.url, data).content.decode()
        self.assertIn('id="sidebar"', html)
        self.assertIn("2 issues", html)
        self.assertEqual(html.count('name="_selected_action"'), 2)
        self.assertIn('data-dialogs="assign"', self.get())

    def test_dialog_form_has_the_request_and_queryset(self):
        @action(form=ReasonForm)
        def reject(model_admin, request, queryset, form):
            raise AssertionError

        data = {"action": "reject", "index": 0, "_selected_action": self.issue.pk}
        with mock.patch.object(IssueAdmin, "actions", [reject]):
            data |= {"_confirm": 1, "dialog-reason": "bad"}
            self.assertContains(self.client.post(self.url, data), "boss 1")

    def test_more_than_three_buttons_go_into_a_menu(self):
        def build(name):
            def func(model_admin, request, queryset):
                pass

            func.__name__ = name
            return action(func, location="list")

        # Phones have all of them in the menu, so the ones with a button are in there too.
        for count, buttons, phone_only in ((1, 1, True), (3, 3, True), (4, 2, False)):
            built = [build(f"a{i}") for i in range(count)]
            with mock.patch.object(IssueAdmin, "actions", built):
                bar = self.get().split('class="topbar-actions"')[1].split("</form>")[0]
            self.assertEqual('<details class="menu phone-only">' in bar, phone_only)
            self.assertEqual(bar.count('class="button not-phone"'), buttons)
            menu = bar.split('class="menu-panel"')[1]
            self.assertEqual(menu.count('name="LIST-action"'), count)

    def test_mistakes_are_reported(self):
        with self.assertRaisesMessage(ValueError, "Use one of selection, form, row, list"):
            action(location="rows")

        @action(location="row", permissions=["fly"], icon="chek")
        def fly(model_admin, request, queryset):
            pass

        with mock.patch.object(IssueAdmin, "actions", [fly]):
            errors = admin.site._registry[Issue].check()
            self.assertEqual(
                [e.id for e in errors], ["unchained.E007" if NATIVE_ACTIONS else "admin.E129"]
            )
            self.assertIn("'chek' in the action IssueAdmin.fly", checks.check_icons(None)[0].msg)
        with mock.patch.object(TeamAdmin, "actions", [fly]):
            self.assertEqual(
                [w.id for w in checks.check_action_locations(None)], ["unchained.W003"]
            )
