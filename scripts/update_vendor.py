#!/usr/bin/env python3
"""Refresh vendored front-end files from npm. Usage: python scripts/update_vendor.py

Maintainers only: users of the theme never need this (or Node).
"""

import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

# npm's "latest" tag still points at htmx 2; version 4 is published under "next".
HTMX = "4.0.2"
LUCIDE = "1.96.0"

PKG = Path(__file__).resolve().parent.parent / "src" / "unchained"
VENDOR = PKG / "static" / "unchained" / "vendor"
IMG = PKG / "static" / "admin" / "img"

# Django's own JS and templates reference these files with <img>, which can't inherit
# currentColor, so they get a mid-tone that reads on both light and dark backgrounds.
GRAY, GREEN, RED = "#8b8b8f", "#2b9a44", "#e5484d"
ADMIN_IMAGES = {
    "icon-yes": ("check", GREEN, 3),
    "icon-no": ("x", RED, 3),
    "icon-unknown": ("minus", GRAY, 3),
    "icon-addlink": ("plus", GRAY),
    "icon-changelink": ("pencil", GRAY),
    "icon-viewlink": ("eye", GRAY),
    "icon-deletelink": ("trash-2", GRAY),
    "icon-calendar": ("calendar", GRAY),
    "icon-clock": ("clock", GRAY),
    "inline-delete": ("x", GRAY),
    "search": ("search", GRAY),
}


def package(name, version):
    base = name.rsplit("/", 1)[-1]
    url = f"https://registry.npmjs.org/{name}/-/{base}-{version}.tgz"
    data = subprocess.run(["curl", "-fsSL", url], check=True, capture_output=True).stdout
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")


def read(tar, path):
    return tar.extractfile(f"package/{path}").read().decode()


def main():
    (VENDOR / "htmx.min.js").write_text(read(package("htmx.org", HTMX), "dist/htmx.min.js"))

    lucide = package("lucide-static", LUCIDE)
    icons = {}
    for member in lucide.getnames():
        if match := re.fullmatch(r"package/icons/([a-z0-9-]+)\.svg", member):
            svg = lucide.extractfile(member).read().decode()
            body = re.search(r"<svg[^>]*>(.*)</svg>", svg, re.S).group(1)
            icons[match.group(1)] = re.sub(r"\s*\n\s*", "", body).replace(" />", "/>").strip()
    # One icon per line, so upgrades give a readable diff.
    lines = ",\n".join(f"{json.dumps(k)}:{json.dumps(v)}" for k, v in sorted(icons.items()))
    (PKG / "lucide.json").write_text("{\n" + lines + "\n}\n")
    (PKG / "LICENSE.lucide").write_text(read(lucide, "LICENSE"))

    for filename, (name, color, *width) in ADMIN_IMAGES.items():
        (IMG / f"{filename}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" '
            f'fill="none" stroke="{color}" stroke-width="{width[0] if width else 2}" '
            f'stroke-linecap="round" stroke-linejoin="round">{icons[name]}</svg>\n'
        )
    print(f"htmx {HTMX}, Lucide {LUCIDE} ({len(icons)} icons)")


if __name__ == "__main__":
    main()
