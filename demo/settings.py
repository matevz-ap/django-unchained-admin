"""Demo project settings, also used by the test suite. Not for production."""

from pathlib import Path

import django

BASE_DIR = Path(__file__).resolve().parent
SECRET_KEY = "demo-only"
DEBUG = True
ALLOWED_HOSTS = ["*"]
ROOT_URLCONF = "urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
STATIC_URL = "/static/"

INSTALLED_APPS = [
    "unchained",  # before django.contrib.admin
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "tasks",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}

# The theme works under a strict policy: no inline scripts, inline styles or eval.
if django.VERSION >= (6, 0):
    from django.utils.csp import CSP

    MIDDLEWARE.insert(1, "django.middleware.csp.ContentSecurityPolicyMiddleware")
    SECURE_CSP = {"default-src": [CSP.SELF], "img-src": [CSP.SELF, "data:"]}

UNCHAINED = {
    "SEARCH": "tasks.admin.search",
    "SIDEBAR": [
        {"items": ["home", "tasks.Issue", "tasks.Project"]},
        {
            "title": "Setup",
            "items": ["tasks.Team", {"model": "tasks.Label", "title": "Labels", "icon": "bolt"}],
        },
        "*",
    ],
    "SITE_LINKS": [
        {
            "title": "Documentation",
            "icon": "book-open",
            "link": "https://github.com/matevz-ap/django-unchained-admin#readme",
        },
    ],
    "PAGE_MENUS": [
        {
            "object": "tasks.Project",
            "display": "dropdown",
            "items": ["tasks.Project", {"model": "tasks.Issue", "field": "project"}],
        },
        {
            "object": "tasks.Team",
            "items": [
                "tasks.Team",
                {"model": "tasks.Project", "field": "team"},
                {"model": "tasks.Issue", "field": "project__team"},
            ],
        },
        {"items": ["tasks.Issue", "tasks.Project", "tasks.Team"], "display": "dropdown"},
        {"items": ["auth.User", "auth.Group"]},
    ],
}
