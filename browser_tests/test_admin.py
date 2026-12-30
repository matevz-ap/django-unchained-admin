"""Optional Chromium tests. The Django test runner supplies a temporary database and server."""

import re
from functools import partial
from unittest import mock
from urllib.parse import parse_qsl

from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings
from django.urls import reverse
from django.utils.html import format_html
from playwright.sync_api import expect, sync_playwright
from tasks.admin import IssueAdmin
from tasks.models import Issue, Project, Team


class AdminBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        team = Team.objects.create(name="Studio")
        Project.objects.create(name="Summer", team=team)
        Issue.objects.create(title="Urgent task", priority=4, blocked=True)
        self.issue_pk = Issue.objects.create(title="Regular task", blocked=True).pk
        self.client.force_login(get_user_model().objects.create_superuser("tester"))

        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch()
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.set_default_timeout(5000)
        self.page.context.add_cookies(
            [
                {"url": self.live_server_url, "name": key, "value": cookie.value}
                for key, cookie in self.client.cookies.items()
            ]
        )
        self.errors = []
        self.page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        self.url = self.live_server_url + reverse("admin:tasks_issue_changelist")
        self.page.goto(self.url)

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def test_filter_history_and_list_action(self):
        page = self.page
        regular = page.get_by_role("link", name="Regular task")
        sidebar = page.locator("#sidebar").element_handle()
        page.get_by_role("link", name="Urgent", exact=True).click()
        expect(regular).to_have_count(0)
        self.assertTrue(sidebar.evaluate("element => element.isConnected"))
        page.go_back()
        expect(regular).to_be_visible()
        page.get_by_role("link", name="Urgent", exact=True).click()
        expect(regular).to_have_count(0)
        page.get_by_role("button", name="Unblock all").click()
        page.locator("#action-dialog").get_by_role("button", name="Unblock").click()
        expect(page.locator(".messagelist")).to_contain_text("Unblocked 1")

    def test_sheet_autocomplete_and_save(self):
        page = self.page
        page.locator("#action-toggle").check()
        page.get_by_role("link", name="Regular task").click()
        sheet = page.frame_locator("#sheet iframe")
        team = sheet.get_by_role("combobox", name="team", exact=True)
        team.fill("Studio")
        sheet.get_by_role("option", name="Studio").click()
        project = sheet.get_by_role("combobox", name="project", exact=True)
        project.fill("Summ")
        sheet.get_by_role("option", name="Summer", exact=False).click()
        expect(project).to_have_value("Summer")
        team.fill("")
        team.press("Tab")
        expect(project).to_have_value("")
        sheet.locator("#id_title").fill("Updated task")
        sheet.locator('[name="_save"]').click()
        expect(
            page.locator("#result_list").get_by_role("link", name="Updated task")
        ).to_be_visible()
        expect(page.locator(".selection-bar")).to_contain_text("2 selected")
        expect(page.locator("#sheet")).not_to_be_visible()

    def open_overview(self):
        page = self.page
        page.goto(self.live_server_url + reverse("admin:tasks_project_changelist"))
        page.get_by_role("link", name="Overview").click()
        frame = page.frame_locator("#sheet iframe")
        expect(frame.get_by_role("heading", name="Summer")).to_be_visible()
        return frame

    def test_page_in_a_sheet(self):
        page = self.page
        frame = self.open_overview()
        list_url = page.url
        sheet = page.locator("#sheet")
        full_page = sheet.get_by_role("link", name="Open full page")
        frame.get_by_role("link", name="Issues").click()  # stays in the sheet
        expect(frame.get_by_text("No issues.")).to_be_visible()
        expect(sheet).not_to_have_attribute("aria-busy", "true")
        expect(full_page).to_have_attribute("href", re.compile(r"/overview/\?issues$"))
        page.keyboard.press("Escape")
        expect(sheet).not_to_be_visible()
        expect(page.locator("#sheet iframe")).to_have_count(0)
        expect(page.get_by_role("link", name="Overview")).to_be_focused()
        self.assertEqual(page.url, list_url)

    def test_page_in_a_sheet_asks_before_losing_a_text(self):
        page = self.page
        frame = self.open_overview()
        frame.locator("#content").evaluate("el => el.append(document.createElement('textarea'))")
        frame.locator("textarea").fill("A note")
        sheet = page.locator("#sheet")
        questions = []
        page.once("dialog", lambda dialog: (questions.append(dialog.message), dialog.dismiss()))
        sheet.get_by_role("button", name="Close").click()
        expect(sheet).to_be_visible()
        page.once("dialog", lambda dialog: (questions.append(dialog.message), dialog.accept()))
        sheet.get_by_role("button", name="Close").click()
        expect(sheet).not_to_be_visible()
        self.assertEqual(questions, ["Close without saving your changes?"] * 2)

    def test_page_that_may_not_be_framed_opens_in_full(self):
        frame = self.open_overview()

        def deny(route):  # like Django's clickjacking middleware, which the demo doesn't use
            response = route.fetch()
            route.fulfill(
                response=response, headers={**response.headers, "x-frame-options": "DENY"}
            )

        self.page.route("**/admin/tasks/label/", deny)
        frame.locator("#content").evaluate(
            "el => el.insertAdjacentHTML('beforeend', '<a href=\"/admin/tasks/label/\">Labels</a>')"
        )
        frame.get_by_role("link", name="Labels").click()
        expect(self.page).to_have_url(re.compile("/admin/tasks/label/$"))

    def test_sheet_links_open_normally_on_small_screens(self):
        page = self.page
        page.set_viewport_size({"width": 800, "height": 800})
        page.goto(self.live_server_url + reverse("admin:tasks_project_changelist"))
        page.get_by_role("link", name="Overview").click()
        expect(page).to_have_url(re.compile("/overview/$"))

    def test_editable_list_warns_only_for_unsaved_edits(self):
        page = self.page
        page.goto(self.live_server_url + reverse("admin:tasks_team_changelist"))
        page.locator("#action-toggle").check()
        check = "() => !dispatchEvent(new Event('beforeunload', {cancelable: true}))"
        self.assertFalse(page.evaluate(check))
        page.locator("#id_form-0-active").uncheck()
        self.assertTrue(page.evaluate(check))
        page.locator('[name="_save"]').click()
        expect(page.locator(".messagelist")).to_contain_text("changed successfully")

    def test_save_stays_in_view_in_a_long_editable_list(self):
        page = self.page
        page.goto(self.live_server_url + reverse("admin:tasks_team_changelist"))
        page.locator("#result_list tbody tr").evaluate("row => (row.style.height = '2000px')")
        save = page.locator('.changelist-footer [name="_save"]')
        expect(save).to_be_in_viewport(ratio=1)
        # A field that gets the focus isn't left behind the bar.
        bottom = "element => element.getBoundingClientRect().bottom"
        active = page.locator("#id_form-0-active")
        active.focus()
        bar_top = page.locator(".changelist-footer").evaluate("e => e.getBoundingClientRect().top")
        self.assertLessEqual(active.evaluate(bottom), bar_top)
        page.locator("#id_form-0-active").uncheck()
        save.click()
        expect(page.locator(".messagelist")).to_contain_text("changed successfully")

    def test_list_field_sends_only_its_own_value(self):
        def rating(model_admin, obj):
            return format_html(
                '<select name="rating" aria-label="{0}" hx-post="/rate/" hx-swap="none">'
                "<option>1</option><option>5</option></select>"
                '<button type="button" name="toggle" value="on" hx-post="/rate/" hx-swap="none"'
                """ hx-vals='{{"pk": "{1}"}}' hx-include="previous select">Rate {0}</button>"""
                '<input name="note" aria-label="Note {0}" value="{1}" hx-post="/rate/"'
                ' hx-swap="none" hx-include="closest form">',
                obj.title,
                obj.pk,
            )

        page = self.page
        page.route("**/rate/", lambda route: route.fulfill(status=204))

        def sent(action):
            with page.expect_request("**/rate/") as request:
                action()
            return parse_qsl(request.value.post_data)

        columns = [*IssueAdmin.list_display, "rating"]
        with (
            mock.patch.object(IssueAdmin, "rating", rating, create=True),
            mock.patch.object(IssueAdmin, "list_display", columns),
        ):
            page.goto(self.url)
            page.locator("#action-toggle").check()
            for title in ("Urgent task", "Regular task"):
                field = page.get_by_role("combobox", name=title, exact=True)
                self.assertEqual(sent(partial(field.select_option, "5")), [("rating", "5")])
            page.get_by_role("combobox", name="Urgent task", exact=True).select_option("1")
            button = page.get_by_role("button", name="Rate Regular task")
            self.assertCountEqual(
                sent(button.click), [("toggle", "on"), ("rating", "5"), ("pk", str(self.issue_pk))]
            )
            note = page.get_by_label("Note Regular task")
            note.fill("x")
            names = [name for name, _ in sent(lambda: note.press("Tab"))]
            self.assertEqual(names.count("rating"), 2)
            self.assertEqual(names.count("_selected_action"), 2)

    def test_list_field_reverts_or_removes_its_row(self):
        def state(model_admin, obj):
            return format_html(
                '<select name="state" aria-label="State {0}" hx-post="/save/" hx-swap="none"'
                " data-revert><option>1</option><option>5</option></select>"
                '<input type="checkbox" aria-label="Done {0}" hx-post="/save/"'
                ' hx-trigger="change" hx-swap="outerHTML" data-revert data-remove-row>',
                obj.title,
            )

        page = self.page
        answer = {"status": 422, "body": "Not allowed."}
        page.route("**/save/", lambda route: route.fulfill(**answer))
        messages = []
        page.on("dialog", lambda dialog: (messages.append(dialog.message), dialog.accept()))
        with (
            mock.patch.object(IssueAdmin, "state", state, create=True),
            mock.patch.object(IssueAdmin, "list_display", [*IssueAdmin.list_display, "state"]),
        ):
            page.goto(self.url)
            select = page.get_by_label("State Regular task")
            box = page.get_by_label("Done Regular task")
            select.select_option("5")
            expect(select).to_have_attribute("data-unsaved", "")
            expect(select).to_have_value("1")
            box.click()
            expect(box).to_have_attribute("data-unsaved", "")
            expect(box).not_to_be_checked()
            self.assertEqual(messages, ["Not allowed."] * 2)

            answer.update(status=200, body="<b>ok</b>")
            select.select_option("5")
            expect(select).to_have_class("saved")
            expect(select).not_to_have_attribute("data-unsaved", "")
            answer.update(status=500)
            select.select_option("1")
            expect(select).to_have_value("5")
            self.assertEqual(messages[2:], ["Could not save the change."])

            answer.update(status=200)
            box.click()
            expect(box).to_have_count(0)
            expect(page.get_by_role("link", name="Regular task")).to_have_count(0)
            expect(page.get_by_role("link", name="Urgent task")).to_be_visible()

    def test_combobox_script_can_load_twice(self):
        page = self.page
        page.goto(self.live_server_url + reverse("admin:tasks_issue_add"))
        page.add_script_tag(url="/static/unchained/combobox.js")
        expect(page.locator("u-combobox input").first).to_be_visible()

    def test_mobile_filter_panel(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator(".more-filters").click()
        panel = page.locator("#filter-panel")
        panel.get_by_role("checkbox", name="Urgent").check()
        expect(panel.locator(".result-count")).to_have_text("1 issue")
        panel.get_by_role("button", name="Close", exact=True).click()
        expect(page.get_by_role("link", name="Urgent task")).to_be_visible()
        expect(page.get_by_role("link", name="Regular task")).to_have_count(0)

    def test_wide_list_scrolls_inside_the_page(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        wider = "element => element.scrollWidth > element.clientWidth"
        self.assertTrue(page.locator(".results").evaluate(wider))
        self.assertFalse(page.locator("html").evaluate(wider))

    @mock.patch.multiple(IssueAdmin, list_count="on_demand", list_per_page=1)
    def test_exact_count_keeps_selection_and_resets_after_filtering(self):
        page = self.page
        page.reload()
        page.locator("#action-toggle").check()
        page.locator("[data-select-across]").click()
        expect(page.locator(".selection-bar")).to_contain_text("All selected")
        page.get_by_role("button", name="1+ issues").click()
        expect(page.locator(".toolbar > .result-count")).to_have_text("2 issues")
        expect(page.locator("#filter-panel .result-count")).to_have_text("2 issues")
        expect(page.locator(".selection-bar")).to_contain_text("2 selected")
        page.get_by_role("link", name="Urgent", exact=True).click()
        expect(page.locator(".toolbar > .result-count")).to_have_text("1 issue")
        expect(page.locator("button[data-count]")).to_have_count(0)

    @mock.patch.object(IssueAdmin, "list_panels_open", True)
    def test_open_panels_keep_their_state_after_sheet_save(self):
        page = self.page
        page.reload()
        opened = page.locator("tr.panels:not([hidden])")
        expect(opened).to_have_count(2)
        page.locator(".row-toggle button").first.click()
        expect(opened).to_have_count(1)
        page.get_by_role("link", name="Regular task").click()
        frame = page.frame_locator("#sheet iframe")
        frame.locator('[name="_save"]').click()
        expect(page.locator(".messagelist")).to_contain_text("changed successfully")
        expect(opened).to_have_count(1)
        expect(page.locator(".row-toggle button").first).to_have_attribute("aria-expanded", "false")

    def test_row_link_opens_the_project_issues_in_a_new_tab(self):
        page = self.page
        page.goto(self.live_server_url + reverse("admin:tasks_project_changelist"))
        page.locator(".row-actions button").click()
        link = page.get_by_role("link", name="View issues")
        expect(link).to_be_focused()
        with page.expect_popup() as popup:
            link.click()
        popup.value.wait_for_load_state()
        self.assertTrue(popup.value.url.startswith(self.url + "?project__id__exact="))
        popup.value.close()

    def test_palette_finds_site_links_once(self):
        page = self.page
        links = ["tasks.Issue", {"title": "Handbook", "icon": "book-open", "link": "/handbook"}]
        with override_settings(UNCHAINED={"SITE_LINKS": links}):
            page.goto(self.url)
        page.keyboard.press("Control+k")
        palette = page.locator("#palette")
        expect(palette.get_by_role("link", name="Handbook", exact=True)).to_be_visible()
        expect(palette.get_by_role("link", name="Issues", exact=True)).to_have_count(1)

    @override_settings(UNCHAINED={"SIDEBAR": [{"items": ["home", "tasks.Issue"]}]})
    def test_palette_finds_models_that_are_not_in_the_sidebar(self):
        page = self.page
        page.reload()
        expect(page.locator("#sidebar nav a")).to_have_count(2)
        page.keyboard.press("ControlOrMeta+k")
        palette = page.locator("#palette")
        palette.get_by_role("searchbox").fill("proj")
        found = palette.get_by_role("link", name="Projects", exact=True)
        expect(found).to_be_visible()
        icon = found.locator("use").get_attribute("href")
        expect(page.locator(f"symbol{icon}")).to_have_count(1)
        page.keyboard.press("Enter")
        page.wait_for_url("**" + reverse("admin:tasks_project_changelist"))

    def test_closed_sidebar_section_is_remembered(self):
        page = self.page
        page.goto(self.live_server_url + reverse("admin:tasks_team_changelist"))
        sidebar = page.locator("#sidebar")
        title = sidebar.get_by_role("button", name="Setup")
        title.click()
        for _ in range(2):
            expect(title).to_have_attribute("aria-expanded", "false")
            expect(sidebar.get_by_role("link", name="Labels")).not_to_be_visible()
            expect(sidebar.get_by_role("link", name="Teams")).to_be_visible()  # the current page
            page.reload()
        title.click()
        page.reload()
        expect(sidebar.get_by_role("link", name="Labels")).to_be_visible()

    def test_date_picker_is_above_the_save_bar(self):
        page = self.page
        page.goto(self.live_server_url + f"/admin/tasks/issue/{self.issue_pk}/change/")
        page.locator(".date-icon").first.click()
        page.locator(".calendarbox").first.get_by_text("Today", exact=True).click()
        expect(page.locator(".vDateField").first).not_to_have_value("")

    def test_tab_shows_its_sections(self):
        page = self.page
        page.goto(self.live_server_url + f"/admin/tasks/issue/{self.issue_pk}/change/")
        dates = page.get_by_role("heading", name="Dates")
        expect(dates).to_be_visible()
        expect(page.get_by_role("tab", name="Dates")).to_have_count(0)
        page.get_by_role("tab", name="Labels").click()
        expect(dates).not_to_be_visible()

    def test_lazy_totals_follow_the_filters(self):
        with mock.patch.object(IssueAdmin, "list_totals_lazy", True):
            self.page.goto(self.url)
            totals = self.page.locator("dl.totals:not([aria-busy])")
            expect(totals).to_be_visible()
            self.assertNotIn("…", totals.inner_text())
            self.page.get_by_role("link", name="Urgent", exact=True).click()
            expect(self.page).to_have_url(re.compile("priority"))
            expect(totals).to_be_visible()
            self.assertNotIn("…", totals.inner_text())
