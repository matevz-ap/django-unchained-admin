"""
Icon lookup.

``{% icon "name" %}`` resolves, in order:

1. ``templates/unchained/icons/<name>.svg`` in any template directory or installed app
2. the bundled Lucide set (``lucide.json``)

Anything that isn't a slug (an emoji, a letter) is rendered as text.
"""

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from django.conf import settings
from django.template import TemplateDoesNotExist
from django.template.loader import get_template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

logger = logging.getLogger("unchained")

SLUG = re.compile(r"[a-z][a-z0-9_-]*")
SVG = re.compile(r"<svg\b([^>]*)>(.*)</svg>", re.S)
ATTR = re.compile(r"""([\w:-]+)\s*=\s*["']([^"']*)["']""")
PAINT = ("fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin")
FALLBACK = "circle-help"


class Symbol(NamedTuple):
    view_box: str
    paint: str  # presentation attributes that differ from the theme's stroke style
    body: str


@lru_cache(maxsize=1)
def lucide():
    return json.loads(Path(__file__).with_name("lucide.json").read_text())


def parse_svg(source):
    match = SVG.search(source)
    if not match:
        raise ValueError("no <svg> element found")
    attrs = dict(ATTR.findall(match[1]))
    if attrs.get("stroke") == "currentColor" and attrs.get("fill") == "none":
        paint = {}  # Lucide-style outline icon: the theme's CSS controls the stroke.
    else:
        paint = {"fill": "currentColor", "stroke": "none"}
        paint.update({k: attrs[k] for k in PAINT if k in attrs})
    view_box = attrs.get("viewBox") or f"0 0 {attrs.get('width', 24)} {attrs.get('height', 24)}"
    return Symbol(view_box, "".join(f' {k}="{v}"' for k, v in paint.items()), match[2].strip())


def _find(name):
    try:
        source = get_template(f"unchained/icons/{name}.svg").render()
    except TemplateDoesNotExist:
        body = lucide().get(name)
        return Symbol("0 0 24 24", "", body) if body else None
    return parse_svg(source)


_find_cached = lru_cache(maxsize=None)(_find)


def find(name):
    """Return the Symbol for ``name`` or None. Cached unless DEBUG is on."""
    return _find(name) if settings.DEBUG else _find_cached(name)


def _color(color):
    return format_html(' data-color="{}"', color) if color else ""


# Lists repeat the same few icons on every row. Typed, because safe strings are equal to plain
# ones but aren't escaped. The symbol is part of the key, so edited icons show up in DEBUG.
@lru_cache(maxsize=1024, typed=True)
def _svg(css_class, color, name, symbol):
    """The full SVG of a symbol or, without one, a reference to ``name`` in the sprite."""
    if symbol is None:
        return format_html(
            '<svg class="{}"{} aria-hidden="true"><use href="#i-{}"/></svg>',
            css_class,
            _color(color),
            name,
        )
    body = f"<g{symbol.paint}>{symbol.body}</g>" if symbol.paint else symbol.body
    return format_html(
        '<svg class="{}"{} aria-hidden="true" viewBox="{}">{}</svg>',
        css_class,
        _color(color),
        symbol.view_box,
        mark_safe(body),
    )


def render(name, *, css_class="", color="", used=None):
    """
    Return the HTML for an icon.

    ``used`` is the page's icon registry. With one, the icon is a short ``<use>``
    reference and its shape is written once by ``{% icon_sprite %}``. Without one
    (Python code, form widgets, pages outside the theme) the full SVG is inlined.
    """
    if not name:
        return ""
    css_class = f"icon {css_class}".strip()
    if not SLUG.fullmatch(str(name)):
        return format_html(
            '<span class="{}"{} aria-hidden="true">{}</span>', css_class, _color(color), name
        )

    symbol = used.get(name) if used is not None else None
    if symbol is None:
        symbol = find(name)
        if symbol is None:
            logger.warning("Unknown icon %r", name)
            name, symbol = FALLBACK, find(FALLBACK)
        if used is not None:
            used[name] = symbol
    return _svg(css_class, color, name, symbol if used is None else None)


def sprite(used):
    return mark_safe(
        "".join(
            f'<symbol id="i-{name}" viewBox="{s.view_box}"{s.paint}>{s.body}</symbol>'
            for name, s in used.items()
        )
    )


def icon(name, *, color="", css_class=""):
    """Icon HTML for use in Python, e.g. in a ``list_display`` method."""
    return render(name, color=color, css_class=css_class)
