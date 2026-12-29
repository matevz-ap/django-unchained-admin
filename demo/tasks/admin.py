from datetime import timedelta

from django import forms
from django.contrib import admin, messages
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from django.shortcuts import render
from django.urls import path, reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.html import format_html
from django.views.decorators.clickjacking import xframe_options_sameorigin

from unchained.admin import (
    Autocomplete,
    DialogForm,
    ModelAdmin,
    ModelAutocomplete,
    Panel,
    TablePanel,
    TabularInline,
    action,
)
from unchained.filters import (
    AutocompleteFilter,
    MultipleChoiceFilter,
    RangeFilter,
    TextFilter,
)
from unchained.icons import icon

from .models import Comment, Issue, Label, Project, Team

PRIORITY_ICONS = {
    1: ("signal-low", "gray"),
    2: ("signal-medium", "gray"),
    3: ("signal-high", "orange"),
    4: ("circle-alert", "red"),
}


REGIONS = {"AT": "Austria", "DE": "Germany", "HR": "Croatia", "IT": "Italy", "SI": "Slovenia"}


class ProjectAutocomplete(ModelAutocomplete):
    """Only the chosen team's projects."""

    depends_on = ["team"]
    search_fields = ["name", "team__name"]

    def get_queryset(self, request, queryset, values):
        queryset = queryset.select_related("team")
        if team := values.get("team"):
            queryset = queryset.filter(team=team)
        return queryset

    def get_description(self, project):
        return project.team.name

    def get_icon(self, project):
        return "folder-kanban", "blue"


class RegionAutocomplete(Autocomplete):
    """Suggestions that don't come from the database."""

    placeholder = "Search countries"

    def search(self, request, term, values):
        return [
            {"value": code, "label": name, "description": code}
            for code, name in REGIONS.items()
            if term.lower() in name.lower()
        ]

    def get_value_label(self, value):
        return REGIONS.get(value, value)


class ProjectFilter(AutocompleteFilter):
    autocomplete = ProjectAutocomplete
    multiple = True


def search(request, term):
    """Issues for the ⌘K search."""
    issue_admin = admin.site.get_model_admin(Issue)
    if not issue_admin.has_view_or_change_permission(request):
        return []
    issues = issue_admin.get_queryset(request).filter(title__icontains=term)
    return [
        {
            "title": issue.title,
            "description": issue.project,
            "icon": IssueAdmin.list_group_icons[issue.status],
            "link": reverse("admin:tasks_issue_change", args=[issue.pk]),
        }
        for issue in issues.select_related("project")[:8]
        if issue_admin.has_view_or_change_permission(request, issue)
    ]


def overdue(request):
    return {
        "due__lte": timezone.localdate() - timedelta(days=1),
        "status__exact": [Issue.Status.TODO, Issue.Status.REVIEW, Issue.Status.RUNNING],
    }


class CommentInline(TabularInline):
    model = Comment
    extra = 1
    autocomplete_fields = ["author"]
    classes = ["tab"]


class CommentsPanel(TablePanel):
    related_name = "comments"
    fields = ["text", "author"]


class SummaryPanel(Panel):
    template_name = "tasks/summary_panel.html"


class AssignForm(DialogForm):
    assignee = forms.ModelChoiceField(get_user_model().objects.order_by("username"))
    comment = forms.CharField(required=False, help_text="Added to each issue.")


@admin.register(Issue)
class IssueAdmin(ModelAdmin):
    icon = "circle-dot"
    list_display = ["title", "priority_icon", "project", "assignee", "due", "blocked"]
    list_filter = [
        "status",
        ("priority", MultipleChoiceFilter),
        ("project", ProjectFilter),
        ("assignee", AutocompleteFilter),
        ("due", RangeFilter),
        ("title", TextFilter),
        "project__team",
    ]
    list_select_related = ["project", "assignee"]
    list_per_page = 50
    search_fields = ["title", "description"]
    list_group_by = "status"
    list_group_icons = {
        "todo": ("status-todo", "gray"),
        "review": ("status-progress", "purple"),
        "running": ("status-progress", "orange"),
        "done": ("status-done", "blue"),
        "reported": ("status-done", "green"),
    }
    list_views = {
        "Mine": lambda request: {"assignee__id__exact": request.user.pk},
        "Urgent": {"priority__exact": Issue.Priority.URGENT},
        "Overdue": overdue,
        "Unassigned": {"assignee__isnull": True},
    }
    list_totals = {
        "Blocked": Count("pk", filter=Q(blocked=True)),
        "Without a date": Count("pk", filter=Q(due=None)),
    }
    actions = ["mark_done", "assign", "unblock"]
    list_panels = [SummaryPanel, CommentsPanel]
    change_form_sheet = True
    autocomplete_fields = ["team", "assignee", "labels"]
    autocompletes = {"project": ProjectAutocomplete, "region": RegionAutocomplete}
    inlines = [CommentInline]
    fieldsets = [
        (None, {"fields": ["title", ("status", "priority"), "description"]}),
        (
            "Planning",
            {
                "classes": ["tab"],
                "fields": [
                    "team",
                    "project",
                    "assignee",
                    "region",
                    "blocked",
                ],
            },
        ),
        ("Dates", {"fields": [("due", "remind_at")], "classes": ["tab-section"]}),
        ("Labels", {"fields": ["labels"], "classes": ["tab"]}),
    ]
    conditional_fields = {"region": {"team": True}, "remind_at": {"due": True}}

    def sidebar_badge(self, request):
        return self.get_queryset(request).filter(priority=Issue.Priority.URGENT).count(), "red"

    @action(
        description="Mark as done",
        location=["row", "form", "selection"],
        icon="check",
        color="green",
        permissions=["finish"],
    )
    def mark_done(self, request, queryset):
        count = queryset.update(status=Issue.Status.DONE)
        self.message_user(request, f"Marked {count} as done.", messages.SUCCESS)

    def has_finish_permission(self, request, obj=None):
        finished = (Issue.Status.DONE, Issue.Status.REPORTED)
        return self.has_change_permission(request, obj) and not (obj and obj.status in finished)

    @action(
        description="Assign…",
        location=["row", "form", "selection"],
        icon="user-round-plus",
        form=AssignForm,
        submit="Assign",
        permissions=["change"],
    )
    def assign(self, request, queryset, form):
        issues = list(queryset)
        queryset.update(assignee=form.cleaned_data["assignee"])
        if text := form.cleaned_data["comment"]:
            Comment.objects.bulk_create(
                Comment(issue=issue, author=request.user, text=text) for issue in issues
            )
        name = form.cleaned_data["assignee"]
        self.message_user(request, f"Assigned {len(issues)} to {name}.", messages.SUCCESS)

    @action(
        description="Unblock all",
        location="list",
        icon="refresh-cw",
        color="orange",
        confirm="Every blocked issue that matches the filters will be unblocked.",
        submit="Unblock",
        permissions=["change"],
    )
    def unblock(self, request, queryset):
        count = queryset.filter(blocked=True).update(blocked=False)
        self.message_user(request, f"Unblocked {count}.", messages.SUCCESS)

    @admin.display(description="Priority", ordering="priority")
    def priority_icon(self, issue):
        name, color = PRIORITY_ICONS[issue.priority]
        return format_html("{} {}", icon(name, color=color), issue.get_priority_display())


@admin.register(Project)
class ProjectAdmin(ModelAdmin):
    icon = "folder-kanban"
    list_display = ["name", "overview_link", "start", "stage"]
    list_group_by = "team"
    list_count = "on_demand"
    search_fields = ["name"]
    actions = ["issues"]

    @action(description="View issues", location=["row", "form"], link=True, new_tab=True)
    def issues(self, request, obj):
        if admin.site.get_model_admin(Issue).has_view_or_change_permission(request):
            return reverse("admin:tasks_issue_changelist", query={"project__id__exact": obj.pk})

    def get_urls(self):
        view = self.admin_site.admin_view(xframe_options_sameorigin(self.overview))
        return [
            path("<int:pk>/overview/", view, name="tasks_project_overview"),
            *super().get_urls(),
        ]

    def overview(self, request, pk):
        """A page of its own, which the list opens in a sheet."""
        project = self.get_visible_object(request, str(pk))
        issues = admin.site.get_model_admin(Issue)
        context = {
            **self.admin_site.each_context(request),
            "title": project.name,
            "is_popup": True,  # without the sidebar
            "project": project,
            "show_issues": "issues" in request.GET,
            "issues": issues.get_queryset(request).filter(project=project)[:20]
            if issues.has_view_or_change_permission(request)
            else [],
        }
        return render(request, "tasks/project_overview.html", context)

    @admin.display(description="Overview")
    def overview_link(self, project):
        url = reverse("admin:tasks_project_overview", args=[project.pk])
        return format_html('<a href="{}" data-sheet>Overview</a>', url)

    @admin.display(description="Starts", ordering="starts")
    def start(self, project):
        if project.starts is None:
            return None
        return format_html(
            '{}<span class="subtext">{}</span>',
            date_format(project.starts),
            date_format(project.starts, "l"),
        )

    @admin.display(description="Stage", ordering="starts")
    def stage(self, project):
        if project.starts is None:
            return format_html('<span class="badge">{}</span>', "Unscheduled")
        started = project.starts <= timezone.localdate()
        color, text = ("green", "Started") if started else ("blue", "Planned")
        return format_html('<span class="badge" data-color="{}">{}</span>', color, text)


# Plain Django admin classes are themed too.
@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    icon = "🚀"
    list_display = ["name", "active"]
    list_editable = ["active"]
    search_fields = ["name"]


@admin.register(Label)
class LabelAdmin(admin.ModelAdmin):
    search_fields = ["name"]
