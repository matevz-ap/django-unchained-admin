import json
import re
from html import unescape
from unittest import mock

from django import forms
from django.contrib import admin
from django.test import override_settings
from django.urls import reverse
from tasks.admin import (
    IssueAdmin,
    TeamAdmin,
)
from tasks.models import Issue, Project

from unchained.admin import UrlCombobox, UrlComboboxMultiple

from .base import HTMX, AdminTestCase


class ChangeFormTests(AdminTestCase):
    def config(self, url):
        match = re.search(r'data-conditions="([^"]*)"', self.get(url))
        return json.loads(unescape(match[1])) if match else None

    def setUp(self):
        super().setUp()
        self.url = reverse("admin:tasks_issue_change", args=[Issue.objects.first().pk])

    def test_conditions(self):
        conditions = {"region": {"status": ["todo", Issue.Status.DONE], "blocked": True}}
        with mock.patch.object(IssueAdmin, "conditional_fields", conditions):
            expected = {"region": {"status": ["todo", "done"], "blocked": [True]}}
            self.assertEqual(self.config(self.url), {"fields": expected, "values": {}})
            with mock.patch.object(IssueAdmin, "readonly_fields", ["status", "blocked"]):
                values = {"status": ["done"], "blocked": []}
                self.assertEqual(self.config(self.url)["values"], values)
                self.assertEqual(
                    self.config(reverse("admin:tasks_issue_add"))["values"],
                    {"status": [], "blocked": []},
                )
        self.assertIsNone(self.config(reverse("admin:tasks_team_add")))

    def test_conditions_are_checked(self):
        issue_admin = admin.site._registry[Issue]
        for value in (["region"], {"region": "team"}, {"nope": {"team": True}}, {"due": {"x": 1}}):
            with mock.patch.object(IssueAdmin, "conditional_fields", value):
                self.assertEqual([e.id for e in issue_admin.check()], ["unchained.E008"])

    def test_unsaved_warning_can_be_turned_off(self):
        self.assertIn("data-warn-unsaved", self.get(self.url))
        self.assertIn("data-warn-unsaved", self.get(reverse("admin:tasks_team_changelist")))
        self.assertNotIn("data-warn-unsaved", self.get(reverse("admin:tasks_issue_changelist")))
        with mock.patch.object(IssueAdmin, "warn_unsaved", False, create=True):
            self.assertNotIn("data-warn-unsaved", self.get(self.url))
        with override_settings(UNCHAINED={"WARN_UNSAVED": False}):
            self.assertNotIn("data-warn-unsaved", self.get(self.url))

    def test_save_bar_has_a_menu_for_when_it_is_narrow(self):
        html = self.get(self.url)
        self.assertInHTML('<input type="submit" value="Save" class="default" name="_save">', html)
        bar = html[html.index('class="submit-row"') :]
        self.assertIn('<details class="menu" hidden>', bar)

    def test_script_is_only_on_forms(self):
        self.assertIn("unchained/form.js", self.get(self.url))
        self.assertNotIn("unchained/form.js", self.get(reverse("admin:tasks_issue_changelist")))


class SheetTests(AdminTestCase):
    def setUp(self):
        super().setUp()
        self.issue = Issue.objects.first()
        self.form_url = reverse("admin:tasks_issue_change", args=[self.issue.pk])
        self.sheet_url = f"{self.form_url}?_popup=1&_sheet=1"
        self.data = {
            "title": "Renamed",
            "status": "todo",
            "priority": 1,
            "project": self.project.pk,
            "comments-TOTAL_FORMS": 0,
            "comments-INITIAL_FORMS": 0,
            "_popup": 1,
        }

    def test_only_lists_that_ask_for_it(self):
        html = self.get()
        attribute = 'data-form-sheet="/admin/tasks/issue/__pk__/change/"'
        self.assertIn(attribute, html)
        self.assertIn(attribute, self.get(headers=HTMX))
        others = [self.get(self.url + "?_popup=1")]
        with mock.patch.object(IssueAdmin, "list_editable", ["due"]):
            others.append(self.get())
        with mock.patch.object(IssueAdmin, "change_form_sheet", False):
            others.append(self.get())
        with mock.patch.object(TeamAdmin, "change_form_sheet", True, create=True):
            others.append(self.get(reverse("admin:tasks_team_changelist")))
        for html in others:
            self.assertNotIn("data-form-sheet", html)

    def test_every_page_can_open_a_sheet(self):
        for url in (self.url, self.form_url, reverse("admin:index")):
            html = self.get(url)
            self.assertEqual(html.count('<dialog id="sheet"'), 1)
            self.assertIn("unchained/sheet.js", html)
        self.assertNotIn('<dialog id="sheet"', self.get(headers=HTMX))  # it isn't replaced
        self.client.logout()
        html = self.get(reverse("admin:login"))
        self.assertNotIn('id="sheet"', html)
        self.assertNotIn("unchained/sheet.js", html)

    def test_pages_in_the_sheet_have_none(self):
        for url in (
            self.sheet_url,
            reverse("admin:tasks_project_overview", args=[self.project.pk]),
        ):
            html = self.get(url)
            self.assertNotIn('id="sheet"', html)
            self.assertNotIn("unchained/sheet.js", html)

    def test_form_may_be_framed_only_in_the_sheet(self):
        response = self.client.get(self.sheet_url)
        self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")
        self.assertNotContains(response, 'id="sidebar"')
        self.assertNotIn("X-Frame-Options", self.client.get(self.form_url).headers)
        with mock.patch.object(IssueAdmin, "change_form_sheet", False):
            self.assertNotIn("X-Frame-Options", self.client.get(self.sheet_url).headers)

    def test_saving_ends_with_a_message_in_the_list(self):
        response = self.client.post(self.sheet_url, self.data)
        self.assertContains(response, "data-sheet-done")
        self.issue.refresh_from_db()
        self.assertEqual(self.issue.title, "Renamed")
        self.assertIn("was changed successfully", self.get(headers=HTMX))

    def test_filtered_lists(self):
        url = f"{self.form_url}?_changelist_filters=q%3Dissue&_popup=1&_sheet=1"
        action = re.search(r'<form [^>]*action="([^"]*)"', self.get(url))[1]
        self.assertContains(self.client.post(unescape(action), self.data), "data-sheet-done")

    def test_errors_stay_in_the_sheet(self):
        response = self.client.post(self.sheet_url, {**self.data, "title": ""})
        self.assertContains(response, "errornote")
        self.assertNotContains(response, 'id="sidebar"')
        self.assertEqual(response.headers["X-Frame-Options"], "SAMEORIGIN")

    def test_missing_object_closes_the_sheet(self):
        self.issue.delete()
        self.assertContains(self.client.get(self.sheet_url), "data-sheet-done")

    def test_other_popups_are_unchanged(self):
        response = self.client.post(f"{self.form_url}?_popup=1", self.data)
        self.assertContains(response, "data-popup-response")


class UrlComboboxTests(AdminTestCase):
    def test_only_selected_choices_are_loaded(self):
        class Form(forms.Form):
            project = forms.ModelChoiceField(
                Project.objects.all(), widget=UrlCombobox("/search/", min_length=2)
            )
            others = forms.ModelMultipleChoiceField(
                Project.objects.all(), widget=UrlComboboxMultiple("/x/", placeholder="Others")
            )

        with self.assertNumQueries(0):
            html = str(Form())
        self.assertIn('data-url="/search/"', html)
        self.assertIn('data-min-length="2"', html)
        self.assertIn('data-label="Others"', html)
        self.assertNotIn("Launch", html)
        other = Project.objects.create(name="Other", team=self.team)
        form = Form({"project": self.project.pk, "others": [self.project.pk]})
        self.assertTrue(form.is_valid())
        html = str(form)
        self.assertEqual(html.count(f'<option value="{self.project.pk}" selected>Launch'), 2)
        self.assertNotIn(other.name + "</option>", html)
        self.assertIn("Select a valid choice", str(Form({"project": "nope"})))
