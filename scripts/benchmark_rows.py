"""
Columns for benchmark.py that are like those of a busy list: a title with a second line,
alerts, four icon buttons, labels, two progress bars, dates, money and a menu.

The same cells are made with format_html() and with a template for each cell. The values come from
the primary key instead of the database, so that only rendering is measured.
"""

from datetime import date, timedelta

from django.contrib import admin
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

ICONS = {
    "Call": '<path d="M13.8 16.6a1 1 0 0 0 1.2-.3l.4-.5A2 2 0 0 1 17 15h3a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2A18 18 0 0 1 2 4a2 2 0 0 1 2-2h3a2 2 0 0 1 2 2v3a2 2 0 0 1-.8 1.6l-.5.4a1 1 0 0 0-.3 1.2 14 14 0 0 0 6.4 6.4"/>',  # noqa: E501
    "Approve": '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
    "Mail": '<path d="m22 7-9 5.7a2 2 0 0 1-2 0L2 7"/><rect x="2" y="4" width="20" height="16" rx="2"/>',  # noqa: E501
    "Board": '<rect width="7" height="9" x="3" y="3"/><rect width="7" height="5" x="14" y="3"/><rect width="7" height="9" x="14" y="12"/><rect width="7" height="5" x="3" y="16"/>',  # noqa: E501
}
ICONS = {title: mark_safe(path) for title, path in ICONS.items()}
STATUSES = [("green", "Progress"), ("blue", "Finalize"), ("orange", "Planned")]

TEMPLATES = {
    "bench/title.html": '<b>{{ title }}</b><span class="subtext">{{ client }}</span>',
    "bench/alerts.html": (
        "{% for alert in alerts %}"
        '{% include "bench/badge.html" with color="red" text=alert %}{% endfor %}'
    ),
    "bench/badge.html": '<span class="badge" data-color="{{ color }}">{{ text }}</span>',
    "bench/icon.html": (
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{{ path }}</svg>'
    ),
    "bench/buttons.html": (
        '<div class="buttons">{% for title, path in icons.items %}'
        "<a href=\"{% url 'admin:tasks_issue_change' pk %}?tab={{ title|lower }}\" "
        'class="icon-button" title="{{ title }}">{% include "bench/icon.html" %}</a>'
        "{% endfor %}</div>"
    ),
    "bench/bar.html": (
        '<div class="bar">{% for part in parts %}<span data-color="{{ part.color }}">'
        '<i style="width:{{ part.percent }}%"></i>{{ part.text }}</span>{% endfor %}</div>'
    ),
    "bench/progress.html": ('{% for parts in bars %}{% include "bench/bar.html" %}{% endfor %}'),
    "bench/dates.html": '{{ end|date }}<span class="subtext">{{ paid|date }}</span>',
    "bench/confirmed.html": ('{{ percent }}%<span class="subtext">{{ done }}/{{ total }}</span>'),
}
START = date(2026, 12, 1)


def alerts_of(obj):
    return [["Budget"], [], [], ["Budget", "Late"]][obj.pk % 4]


def bars_of(obj):
    n = obj.pk
    return [
        [
            {"color": "blue", "percent": 100, "text": f"{n % 3}d until start"},
            {"color": "green" if n % 5 else "red", "percent": n % 101, "text": f"{n % 40}d left"},
        ],
        [
            {"color": "blue", "percent": n % 5 * 20, "text": f"{n % 5}/5 done"},
            {"color": "gray", "percent": n % 26 * 4, "text": f"{n % 26}/25 tasks"},
        ],
    ]


def dates_of(obj):
    end = START + timedelta(days=obj.pk % 60)
    return end, end + timedelta(days=30)


class CommonColumns:
    list_display_links = None

    @admin.display(description="Show", boolean=True)
    def shown(self, obj):
        return obj.pk % 4 != 0

    @admin.display(description="Views")
    def views(self, obj):
        return f"{obj.pk * 7 % 900}k"

    @admin.display(description="Rate")
    def rate(self, obj):
        return obj.pk % 500 / 100

    @admin.display(description="Budget")
    def budget(self, obj):
        return f"{obj.pk * 10} €"


NAMES = [
    "heading", "alerts", "buttons", "state", "progress", "dates",
    "shown", "views", "rate", "budget", "payments", "confirmed",
]  # fmt: skip


def badge(color, text):
    return format_html('<span class="badge" data-color="{}">{}</span>', color, text)


class FormatHtmlColumns(CommonColumns):
    def heading(self, obj):
        return format_html('<b>{}</b><span class="subtext">{}</span>', obj.title, obj.project or "")

    def alerts(self, obj):
        return format_html_join(
            "", '<span class="badge" data-color="red">{}</span>', ((a,) for a in alerts_of(obj))
        )

    def buttons(self, obj):
        url = reverse("admin:tasks_issue_change", args=[obj.pk])
        links = format_html_join(
            "",
            '<a href="{}?tab={}" class="icon-button" title="{}">'
            '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">{}</svg></a>',
            ((url, title.lower(), title, path) for title, path in ICONS.items()),
        )
        return format_html('<div class="buttons">{}</div>', links)

    def state(self, obj):
        return badge(*STATUSES[obj.pk % 3])

    def progress(self, obj):
        part = '<span data-color="{color}"><i style="width:{percent}%"></i>{text}</span>'
        return format_html_join(
            "",
            '<div class="bar">{}{}</div>',
            ([format_html(part, **values) for values in parts] for parts in bars_of(obj)),
        )

    def dates(self, obj):
        end, paid = dates_of(obj)
        return format_html('{}<span class="subtext">{}</span>', date_format(end), date_format(paid))

    def payments(self, obj):
        return badge("gray", f"{obj.pk} €")

    def confirmed(self, obj):
        n = obj.pk
        return format_html('{}%<span class="subtext">{}/{}</span>', n % 101, n % 12, 11)


class TemplateColumns(CommonColumns):
    def heading(self, obj):
        context = {"title": obj.title, "client": obj.project or ""}
        return render_to_string("bench/title.html", context)

    def alerts(self, obj):
        return render_to_string("bench/alerts.html", {"alerts": alerts_of(obj)})

    def buttons(self, obj):
        return render_to_string("bench/buttons.html", {"pk": obj.pk, "icons": ICONS})

    def state(self, obj):
        color, text = STATUSES[obj.pk % 3]
        return render_to_string("bench/badge.html", {"color": color, "text": text})

    def progress(self, obj):
        return render_to_string("bench/progress.html", {"bars": bars_of(obj)})

    def dates(self, obj):
        end, paid = dates_of(obj)
        return render_to_string("bench/dates.html", {"end": end, "paid": paid})

    def payments(self, obj):
        return render_to_string("bench/badge.html", {"color": "gray", "text": f"{obj.pk} €"})

    def confirmed(self, obj):
        n = obj.pk
        context = {"percent": n % 101, "done": n % 12, "total": 11}
        return render_to_string("bench/confirmed.html", context)


COLUMNS = {"format_html": FormatHtmlColumns, "templates": TemplateColumns}
