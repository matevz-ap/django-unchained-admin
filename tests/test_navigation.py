import re
from html import unescape
from unittest import mock

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.safestring import mark_safe
from tasks.admin import (
    IssueAdmin,
    TeamAdmin,
)
from tasks.models import Comment, Issue, Team

from unchained import checks, conf, icons, page_menus

from .base import HTMX, AdminTestCase


class IconTests(SimpleTestCase):
    def test_lucide_icon_inlined_outside_a_page(self):
        html = Template('{% load unchained %}{% icon "x" %}').render(Context())
        self.assertIn('viewBox="0 0 24 24"', html)
        self.assertIn("<path", html)

    def test_filled_custom_icon_keeps_its_paint(self):
        symbol = icons.find("bolt")  # demo/templates/unchained/icons/bolt.svg
        self.assertEqual(symbol.view_box, "0 0 16 16")
        self.assertIn('fill="currentColor"', symbol.paint)
        self.assertIn('stroke="none"', symbol.paint)

    def test_outline_svg_follows_theme_stroke(self):
        symbol = icons.parse_svg(
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><a/></svg>'
        )
        self.assertEqual(symbol.paint, "")

    def test_emoji_and_letters_are_escaped_text(self):
        self.assertIn(">🚀</span>", icons.icon("🚀"))
        self.assertIn("&lt;b&gt;", icons.icon("<b>"))

    def test_cached_icons_are_kept_apart(self):
        for used in (None, {}):
            with self.subTest(used=used):
                plain = icons.render("x", used=used)
                self.assertEqual(icons.render("x", used=used), plain)
                self.assertNotIn("data-color", plain)
                self.assertIn('data-color="red"', icons.render("x", color="red", used=used))
                self.assertIn('class="icon big"', icons.render("x", css_class="big", used=used))
                # Equal strings, but only one of them is already escaped.
                self.assertIn('"a&amp;b"', icons.render("x", color=mark_safe("a&amp;b"), used=used))
                self.assertIn('"a&amp;amp;b"', icons.render("x", color="a&amp;b", used=used))
        used = {}
        icons.render("x", used=used)
        self.assertIn("x", used)  # a cached icon still gets into the next page's sprite

    def test_unknown_icon_falls_back(self):
        with self.assertLogs("unchained", "WARNING"):
            self.assertIn("<svg", icons.icon("no-such-icon"))

    @override_settings(UNCHAINED={"ICONS": {"auth.User": "usr"}})
    def test_check_suggests_close_names(self):
        messages = [m for m in checks.check_icons(None) if "'usr'" in m.msg]
        self.assertEqual(messages[0].id, "unchained.W001")
        self.assertIn("user", messages[0].hint)

    @override_settings(UNCHAINED={"ICONS": {"auth.User": "crown"}})
    def test_icon_setting(self):
        self.assertEqual(conf.model_icon(get_user_model()), "crown")


class PageTests(AdminTestCase):
    def test_every_page_renders_with_resolved_icons(self):
        issue = Issue.objects.first()
        Comment.objects.create(issue=issue, author=self.user, text="Hi")
        urls = [
            reverse("admin:index"),
            reverse("admin:app_list", args=["tasks"]),
            reverse("admin:password_change"),
            reverse("admin:tasks_issue_add"),
            reverse("admin:tasks_issue_change", args=[issue.pk]),
            reverse("admin:tasks_issue_history", args=[issue.pk]),
            reverse("admin:tasks_issue_delete", args=[issue.pk]),
            reverse("admin:auth_user_change", args=[self.user.pk]),
            reverse("admin:tasks_team_changelist"),
            reverse("admin:tasks_project_changelist"),
            reverse("admin:tasks_label_changelist"),
            self.url,
            self.url + "?_popup=1",
        ]
        for url in urls:
            with self.subTest(url=url):
                html = self.get(url)
                symbols = re.findall(r'<symbol id="i-([\w-]+)"', html)
                self.assertEqual(len(symbols), len(set(symbols)))
                self.assertLessEqual(
                    set(re.findall(r'<use href="#i-([\w-]+)"', html)), set(symbols)
                )
                self.assertEqual(html.count("<main "), 1)

    def test_login_page(self):
        self.client.logout()
        html = self.get(reverse("admin:login"))
        self.assertIn("login-brand", html)
        self.assertNotIn('id="sidebar"', html)

    def test_theme_cookie_is_validated(self):
        for theme in ("light", "gray", "dark"):
            self.client.cookies["unchained_theme"] = theme
            self.assertIn(f'data-theme="{theme}"', self.get())
        self.client.cookies["unchained_theme"] = "evil"
        self.assertNotIn("data-theme=", self.get().split("<body")[0])

    def test_themes_can_be_configured(self):
        themes = {"light": ("Light", "sun"), "sepia": ("Sepia", "coffee")}
        with override_settings(UNCHAINED={"THEMES": themes, "THEME": "sepia"}):
            html = self.get()
            self.assertIn('data-theme="sepia"', html)
            self.assertEqual(re.findall('data-set-theme="(.*?)"', html), ["light", "sepia"])
            self.assertIn('href="#i-coffee"', html)
            self.client.cookies["unchained_theme"] = "light"
            self.assertIn('data-theme="light"', self.get())
            self.client.cookies["unchained_theme"] = "dark"  # no longer offered
            self.assertIn('data-theme="sepia"', self.get())
        with override_settings(UNCHAINED={"THEMES": themes}):
            self.assertIn('data-theme="light"', self.get())
        with override_settings(UNCHAINED={"THEMES": {"light": ("Light", "sun")}}):
            self.assertNotIn("data-set-theme", self.get())

    def test_system_theme_can_be_picked_over_the_default(self):
        with override_settings(UNCHAINED={"THEME": "gray"}):
            self.assertIn('data-theme="gray"', self.get())
            self.client.cookies["unchained_theme"] = "system"
            self.assertNotIn("data-theme=", self.get())

    def test_theme_checks(self):
        self.assertEqual(checks.check_themes(None), [])
        config = {"THEMES": {"my theme": ("Mine", "sun"), "sepia": "Sepia"}, "THEME": "gray"}
        with override_settings(UNCHAINED=config):
            self.assertEqual(
                [e.id for e in checks.check_themes(None)],
                ["unchained.E020", "unchained.E021", "unchained.E022"],
            )
        with override_settings(UNCHAINED={"THEMES": {"sepia": ("Sepia", "cofee")}}):
            self.assertIn("'cofee' in THEMES['sepia']", checks.check_icons(None)[0].msg)

    def test_sidebar_cookie_is_validated(self):
        self.assertNotIn("data-sidebar=", self.get())
        self.client.cookies["unchained_sidebar"] = "collapsed"
        self.assertIn('data-sidebar="collapsed"', self.get())
        self.client.cookies["unchained_sidebar"] = "evil"
        self.assertNotIn("data-sidebar=", self.get())

    @override_settings(
        UNCHAINED={"STYLES": ["my.css"], "SCRIPTS": ["my.js"], "SITE_LOGO": "logo.svg"}
    )
    def test_custom_assets_load_in_order(self):
        html = self.get()
        self.assertLess(html.index("unchained.css"), html.index("/static/my.css"))
        self.assertLess(html.index("unchained.js"), html.index("/static/my.js"))
        self.assertIn('<img src="/static/logo.svg"', html)

    def test_change_list_skips_unused_django_scripts(self):
        html = self.get()
        for name in ("jquery", "xregexp", "actions.js"):
            self.assertNotIn(name, html)
        self.assertIn("jquery", self.get(self.url + "?_popup=1"))  # popups need it
        self.assertIn("jquery", self.get(reverse("admin:tasks_team_changelist")))


class HtmxTests(AdminTestCase):
    def test_partial_contains_only_main(self):
        html = self.get(headers=HTMX)
        self.assertTrue(html.strip().startswith("<main"))
        self.assertNotIn("<html", html)
        self.assertNotIn('id="sidebar"', html)
        self.assertIn('id="icons-partial" class="sprite" hx-swap-oob="true"', html)

    def test_search_form_drops_the_current_query(self):
        self.assertIn('id="changelist-search" action="?"', self.get(self.url + "?p=1"))

    def test_history_restore_gets_full_page(self):
        self.assertIn("<html", self.get(headers={**HTMX, "HX-History-Restore-Request": "true"}))


class PageMenuTests(AdminTestCase):
    """With the demo's menus: of a project, of a team, and of lists."""

    def setUp(self):
        super().setUp()
        self.project_url = reverse("admin:tasks_project_change", args=[self.project.pk])
        self.scope = f"project__id__exact={self.project.pk}"

    def menu(self, url):
        """[(label, url)] and the label of the current page."""
        nav = re.search(
            r'<nav class="[\w-]+" aria-label="Related pages">.*?</nav>', self.get(url), re.S
        )
        if not nav:
            return [], None
        html = re.sub(r"<svg.*?</svg>|<span.*?</span>", "", nav[0])  # icons and emoji
        found = re.findall(r'<a href="(.*?)"( aria-current="page")?>(.*?)</a>', html)
        (active,) = [label for _url, current, label in found if current] or [None]
        return [(label, unescape(url)) for url, _current, label in found], active

    def test_follow_the_object(self):
        expected = [("Project", self.project_url), ("Issues", f"{self.url}?{self.scope}")]
        issue = Issue.objects.first()
        preserved = urlencode({"_changelist_filters": self.scope + "&q=x"})
        for url, active in {
            self.project_url: "Project",
            reverse("admin:tasks_project_history", args=[self.project.pk]): "Project",
            reverse("admin:tasks_project_delete", args=[self.project.pk]): "Project",
            f"{self.url}?{self.scope}": "Issues",
            f"{self.url}?{self.scope}&q=nothing": "Issues",
            reverse("admin:tasks_issue_change", args=[issue.pk]) + f"?{preserved}": "Issues",
            reverse("admin:tasks_issue_add") + f"?{preserved}": "Issues",
        }.items():
            with self.subTest(url=url):
                self.assertEqual(self.menu(url), (expected, active))

    def test_absent_elsewhere(self):
        about_objects = [m for m in conf.get("PAGE_MENUS") if "object" in m]
        for url in (
            self.url,
            f"{self.url}?{self.scope}&_popup=1",
            f"{self.url}?{self.scope}&project__id__exact=99",
            f"{self.url}?project__id__exact=99",
            reverse("admin:tasks_project_changelist"),
            reverse("admin:tasks_project_add"),
            reverse("admin:auth_user_change", args=[self.user.pk]),
            reverse("admin:index"),
        ):
            settings = override_settings(UNCHAINED={"PAGE_MENUS": about_objects})
            with self.subTest(url=url), settings:
                self.assertEqual(self.menu(url), ([], None))

    def test_the_parameter_tells_which_object(self):
        found, active = self.menu(f"{self.url}?project__team__id__exact={self.team.pk}")
        self.assertEqual([label for label, _url in found], ["Team", "Projects", "Issues"])
        self.assertEqual(active, "Issues")

    def test_lists(self):
        users, groups = (
            reverse("admin:auth_user_changelist"),
            reverse("admin:auth_group_changelist"),
        )
        self.assertEqual(self.menu(users), ([("Users", users), ("Groups", groups)], "Users"))
        self.assertEqual(re.findall("<h1>(.*?)</h1>", self.get(users)), ["Users"])
        self.assertEqual(
            [label for label, _ in self.menu(self.url)[0]], ["Issues", "Projects", "Teams"]
        )

    def test_tabs_and_views(self):
        items = ["tasks.Issue", "tasks.Project"]
        url = f"{self.url}?priority__exact=4"
        for display in ("tabs", "dropdown"):
            config = {"PAGE_MENUS": [{"items": items, "display": display}]}
            with self.subTest(display=display), override_settings(UNCHAINED=config):
                html = self.get(url)
                self.assertEqual('<nav class="page-tabs"' in html, display == "tabs")
                self.assertEqual('class="menu page-menu"' in html, display == "dropdown")
                self.assertEqual(html.count("<h1"), 1)
                self.assertEqual(html.count('aria-label="Related pages"'), 1)
                views = html.split('<nav class="list-views"')[1].split("</nav>")[0]
                # The tab of the current page replaces "All".
                self.assertEqual(">All</a>" in views, display == "dropdown")
                self.assertIn('aria-current="true">Urgent', views)

    def test_tabs_on_forms(self):
        url = reverse("admin:tasks_team_change", args=[self.team.pk])
        self.assertEqual(self.menu(url)[1], "Team")
        html = self.get(url)
        self.assertIn('<nav class="page-tabs"', html)
        self.assertIn(f'<a href="{url}">Alpha</a>', html)

    def test_title(self):
        def title(url):
            topbar = self.get(url).split('<header class="topbar">')[1].split("<nav class=")[0]
            return re.findall(r"<(?:a|h1|b)\b[^>]*>([^<]+)<", topbar)

        self.assertEqual(title(self.url), ["Issues"])
        self.assertEqual(title(self.project_url), ["Projects", "Launch"])
        self.assertEqual(title(f"{self.url}?{self.scope}"), ["Projects", "Launch", "Issues"])

    def test_views_and_clear_keep_the_object(self):
        html = self.get(f"{self.url}?{self.scope}&priority__exact=4")
        views = re.search(r'<nav class="list-views".*?</nav>', html, re.S)[0]
        self.assertEqual(views.count("<a "), views.count(self.scope))
        self.assertRegex(views, r'aria-current="true">Urgent')
        self.assertIn(f'<a href="?{self.scope}" class="quiet">', html)
        self.assertIn(f'<a href="{self.project_url}">Launch</a>', html)
        self.assertNotIn('class="quiet"><svg', self.get(f"{self.url}?{self.scope}"))

    def test_filter_beyond_the_limit_is_not_added_to_the_toolbar(self):
        Team.objects.create(name="Beta")  # Django leaves out a relation with one choice
        html = self.get(f"{self.url}?project__team__id__exact={self.team.pk}")
        toolbar, panel = html.split('id="changelist-filter"')[1].split("<dialog", 1)
        self.assertNotIn('data-filter-title="team"', toolbar)
        self.assertIn('data-filter-title="team"', panel)
        # One that is always there stays, so it can be changed.
        toolbar = self.get(f"{self.url}?{self.scope}").split("<dialog")[0]
        self.assertIn('data-filter-title="project"', toolbar)

    def test_adding_fills_in_the_object(self):
        url = reverse("admin:tasks_issue_add")
        for query, project in (
            ({"_changelist_filters": self.scope}, str(self.project.pk)),
            ({"_changelist_filters": self.scope, "project": "7"}, "7"),
            ({}, None),
        ):
            with self.subTest(query=query):
                form = self.client.get(url, query).context["adminform"].form
                self.assertEqual(form.initial.get("project"), project)

    def test_registered_without_being_a_model(self):
        """Like the settings page of django-constance."""

        class Options:
            app_label, label_lower = "constance", "constance.config"

        class Config:
            _meta = Options()

        icon = Template('{% load unchained %}{% app_model_icon "constance" "Config" %}')
        config = {"ICONS": {"constance.Config": "settings"}}
        with (
            mock.patch.dict(admin.site._registry, {Config: None}),
            override_settings(UNCHAINED=config),
        ):
            self.assertEqual(icon.render(Context()), "settings")

        request = RequestFactory().get("/")
        request.user = self.user
        template = Template("{% load unchained %}{% page_menu as menu %}[{{ menu.title }}]")
        context = {"request": request, "opts": Options()}
        self.assertEqual(template.render(Context(context)), "[]")

    def test_permissions(self):
        clerk = get_user_model().objects.create_user("clerk", password="x", is_staff=True)
        clerk.user_permissions.add(Permission.objects.get(codename="view_issue"))
        self.client.force_login(clerk)
        self.assertEqual(self.menu(f"{self.url}?{self.scope}"), ([], None))
        clerk.user_permissions.add(Permission.objects.get(codename="view_project"))
        self.assertEqual(self.menu(f"{self.url}?{self.scope}")[1], "Issues")

    def test_own_links(self):
        report = {"title": "Report", "link": lambda request, pk: f"/report/{pk}/"}
        config = [{"object": "tasks.Project", "items": ["tasks.Project", report]}]
        with override_settings(UNCHAINED={"PAGE_MENUS": config}):
            self.assertEqual(checks.check_page_menus(None), [])
            self.assertEqual(
                self.menu(self.project_url)[0][1], ("Report", f"/report/{self.project.pk}/")
            )

    def test_function(self):
        def get_menu(request, opts, obj):
            if request.path not in (self.url, self.project_url):
                return None
            links = [
                "tasks.Issue",
                {"title": "Filtered", "link": f"{self.project_url}?a=b"},
                {"title": "Hidden", "link": "/x/", "permission": lambda request: False},
            ]
            return {"items": links}

        with override_settings(UNCHAINED={"PAGE_MENUS": [get_menu, {"items": ["tasks.Issue"]}]}):
            self.assertEqual(checks.check_page_menus(None), [])
            expected = [("Issues", self.url), ("Filtered", f"{self.project_url}?a=b")]
            self.assertEqual(self.menu(self.url), (expected, "Issues"))
            self.assertEqual(self.menu(self.project_url), (expected, "Filtered"))
            self.assertEqual(self.menu(reverse("admin:tasks_team_changelist")), ([], None))

    def test_mistakes_are_reported(self):
        self.assertEqual(page_menus.check_page_menus(), [])
        project = {"object": "tasks.Project"}
        for group in (
            "auth",
            "tasks.models.nothing",
            {"items": ["tasks.Nothing"]},
            {"items": [{"title": "No link"}]},
            {**project, "items": ["tasks.Project", "tasks.Issue"]},
            {**project, "items": ["tasks.Project", {"model": "tasks.Issue", "field": "nope"}]},
            {**project, "items": ["tasks.Project", {"model": "tasks.Issue", "field": "title"}]},
            {**project, "items": ["tasks.Project", {"model": "tasks.Issue", "field": "team"}]},
            {**project, "items": [{"model": "tasks.Issue", "field": "project"}]},
            {"items": ["tasks.Issue"], "display": "pills"},
        ):
            with self.subTest(group=group), override_settings(UNCHAINED={"PAGE_MENUS": [group]}):
                self.assertEqual([e.id for e in checks.check_page_menus(None)], ["unchained.E010"])


class SidebarTests(AdminTestCase):
    def nav(self):
        html = self.get().split('<nav aria-label="Sidebar">')[1].split("</nav>")[0]
        titles = re.findall(r"<h2><button[^>]*>([^<]+)<", html)
        return re.findall(r'<a href="([^"]+)"', html), titles, html

    def test_configured_sections_then_remaining_apps(self):
        links, titles, html = self.nav()
        self.assertEqual(titles, ["Setup", "Authentication and Authorization"])
        self.assertEqual(links.count(self.url), 1)
        self.assertRegex(html, rf'<a href="{self.url}" aria-current="page"')

    def test_closed_sections_come_from_the_cookie(self):
        self.assertNotIn("closed", self.nav()[2])
        self.client.cookies["unchained_closed_sections"] = "Authentication%20and%20Authorization&x"
        html = self.nav()[2]
        self.assertEqual(html.count('aria-expanded="false"'), 1)
        self.assertIn('class="nav-section closed" data-title="Authentication and Auth', html)

    @override_settings(UNCHAINED={})
    def test_default_lists_every_app(self):
        self.assertEqual(self.nav()[1], ["Authentication and Authorization", "Tasks"])

    @override_settings(
        UNCHAINED={
            "SIDEBAR": [
                {
                    "items": [
                        {"title": "Docs", "icon": "book", "link": "https://example.com"},
                        {"title": "Pw", "icon": "key", "link": "password_change"},
                        {"title": "No", "icon": "x", "link": "/no", "permission": lambda r: False},
                    ]
                }
            ]
        }
    )
    def test_custom_links_and_permissions(self):
        self.assertEqual(self.nav()[0], ["https://example.com", "/admin/password_change/"])

    def test_site_links(self):
        links = [
            {"title": "Docs", "icon": "book", "link": "https://example.com"},
            {"title": "Pw", "link": "password_change"},
            {"title": "No", "link": "/no", "permission": lambda request: False},
            "tasks.Team",
        ]
        with override_settings(UNCHAINED={"SITE_LINKS": links}):
            html = self.get()
        self.assertEqual(
            re.findall(r'<a href="([^"]+)" data-site-link', html),
            ["https://example.com", "/admin/password_change/", "/admin/tasks/team/"],
        )
        self.assertLess(html.index("data-site-link"), html.index('id="logout-form"'))
        with override_settings(UNCHAINED={}):
            self.assertNotIn("data-site-link", self.get())
        links = [{"title": "Docs", "icon": "bok", "link": "/docs"}]
        with override_settings(UNCHAINED={"SITE_LINKS": links}):
            self.assertIn("SITE_LINKS item 'Docs'", checks.check_icons(None)[0].msg)

    def test_models_without_permission_are_hidden(self):
        staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename="view_issue"))
        self.client.force_login(staff)
        links, titles, _ = self.nav()
        self.assertEqual(titles, [])
        self.assertEqual(links, [reverse("admin:index"), self.url])
        self.assertNotIn("issue/add/", self.get())

    @override_settings(UNCHAINED={"SIDEBAR": [{"items": ["home", "tasks.Issue"]}]})
    def test_models_left_out_are_in_the_search(self):
        def unlisted():
            html = self.get()
            if '<template id="unlisted-models">' not in html:
                return []
            html = html.split('<template id="unlisted-models">')[1].split("</template>")[0]
            return re.findall(r'<a href="([^"]+)"', html)

        self.assertEqual(self.nav()[0], [reverse("admin:index"), self.url])
        names = ["auth_group", "auth_user", "tasks_label", "tasks_project", "tasks_team"]
        expected = [reverse(f"admin:{name}_changelist") for name in names]
        self.assertEqual(sorted(unlisted()), sorted(expected))
        staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        permissions = Permission.objects.filter(codename__in=["view_issue", "view_team"])
        staff.user_permissions.set(permissions)
        self.client.force_login(staff)
        self.assertEqual(unlisted(), [reverse("admin:tasks_team_changelist")])

    def test_nothing_is_added_when_all_models_are_listed(self):
        self.assertNotIn("unlisted-models", self.get())


class RequestlessTests(SimpleTestCase):
    def test_error_page_without_context(self):
        from django.template.loader import render_to_string

        self.assertIn("Page not found", render_to_string("admin/404.html"))
        request = RequestFactory().get("/")
        self.assertIn("Page not found", render_to_string("admin/404.html", request=request))


def failing_badge(request):
    raise RuntimeError


class BadgeTests(AdminTestCase):
    def badges(self):
        return self.get(reverse("admin:index"), headers={"X-Unchained": "badges"})

    def test_page_only_has_a_place_for_them(self):
        Issue.objects.update(priority=4)
        self.assertIn(
            f'<a href="{self.url}" aria-current="page" data-search data-badge', self.get()
        )
        self.assertEqual(
            self.badges().strip(),
            f'<a href="{self.url}"><span class="badge" data-color="red">4</span></a>',
        )

    def test_zero_is_not_shown(self):
        self.assertEqual(self.badges().strip(), "")

    def test_permissions(self):
        Issue.objects.update(priority=4)
        staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.badges().strip(), "")
        self.client.logout()
        response = self.client.get(reverse("admin:index"), headers={"X-Unchained": "badges"})
        self.assertEqual(response.status_code, 302)

    def test_dotted_path_and_failures(self):
        items = [
            {"title": "A", "link": "/a", "badge": f"{__name__}.failing_badge"},
            {"title": "B", "link": "/b", "badge": lambda request: request.user.username},
        ]
        with override_settings(UNCHAINED={"SIDEBAR": [{"items": items}]}):
            with self.assertLogs("unchained", "ERROR"):
                self.assertEqual(
                    self.badges().strip(), '<a href="/b"><span class="badge">boss</span></a>'
                )


class IncludedTemplateTests(AdminTestCase):
    """Templates can be given by name; {% include %} also takes a Template, which is used here."""

    def test_above_the_list(self):
        template = Template("<p>{{ cl.result_count }} of {{ opts.verbose_name_plural }}</p>")
        with mock.patch.object(IssueAdmin, "list_before_template", template, create=True):
            self.assertIn('<div class="list-before"><p>4 of issues</p></div>', self.get())
            partial = self.get(f"{self.url}?status__exact=todo", headers=HTMX)
            self.assertIn("<p>2 of issues</p>", partial)
            self.assertNotIn("list-before", self.get(f"{self.url}?_popup=1"))
        self.assertNotIn("list-before", self.get())

    def test_around_forms_of_any_admin_class(self):
        before = Template("<p>Before {{ original.name|default:'a new one' }}</p>")
        after = Template("<p>After</p>")
        change = reverse("admin:tasks_team_change", args=[self.team.pk])
        with (
            mock.patch.object(TeamAdmin, "change_form_before_template", before, create=True),
            mock.patch.object(TeamAdmin, "change_form_after_template", after, create=True),
        ):
            html = self.get(change)
            self.assertLess(html.index("<p>Before Alpha</p>"), html.index('id="team_form"'))
            end_of_form = html.index("</form>", html.index('id="team_form"'))
            self.assertGreater(html.index("<p>After</p>"), end_of_form)
            self.assertIn("<p>Before a new one</p>", self.get(reverse("admin:tasks_team_add")))
            self.assertIn("<p>After</p>", self.get(f"{change}?_popup=1"))
        self.assertNotIn("form-before", self.get(change))


def find_nothing(request, term):
    return None


class SearchTests(AdminTestCase):
    def search(self, term):
        url = f"{reverse('admin:index')}?{urlencode({'q': term})}"
        return self.get(url, headers={"X-Unchained": "search"}).strip()

    def test_results(self):
        issue = Issue.objects.create(title="<b>Fix</b>", project=self.project)
        html = self.search("fix")
        self.assertEqual(html.count("<a "), 1)
        self.assertIn(f'<a href="{reverse("admin:tasks_issue_change", args=[issue.pk])}">', html)
        self.assertIn("<span>&lt;b&gt;Fix&lt;/b&gt;</span><small>Launch</small>", html)
        self.assertNotIn("<use", html)
        self.assertEqual(self.search("  "), "")

    def test_only_title_and_link_are_required(self):
        def find(request, term):
            return [{"title": f"{term} by {request.user}", "link": "tasks_team_changelist"}]

        with override_settings(UNCHAINED={"SEARCH": find}):
            html = self.search("x")
        self.assertIn(f'<a href="{reverse("admin:tasks_team_changelist")}">', html)
        self.assertIn("<span>x by boss</span></a>", html)

    def test_permissions(self):
        staff = get_user_model().objects.create_user("staff", password="x", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.search("issue"), "")
        self.client.logout()
        response = self.client.get(reverse("admin:index"), headers={"X-Unchained": "search"})
        self.assertEqual(response.status_code, 302)

    def test_is_optional(self):
        self.assertIn(f'data-search="{reverse("admin:index")}"', self.get())
        with override_settings(UNCHAINED={}):
            self.assertNotIn("data-search=", self.get())
            self.assertEqual(self.search("issue"), "")
        with override_settings(UNCHAINED={"SEARCH": f"{__name__}.find_nothing"}):
            self.assertEqual(self.search("issue"), "")
            self.assertEqual(checks.check_search(None), [])

    def test_mistakes_are_reported(self):
        for value in ("tasks.admin.nope", "nope", 3):
            with override_settings(UNCHAINED={"SEARCH": value}):
                self.assertEqual([e.id for e in checks.check_search(None)], ["unchained.E023"])
