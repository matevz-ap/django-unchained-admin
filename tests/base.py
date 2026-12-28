from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from tasks.models import Issue, Project, Team

HTMX = {"HX-Request": "true", "HX-Target": "main#main"}


class AdminTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser("boss", password="x")
        cls.team = Team.objects.create(name="Alpha")
        cls.project = Project.objects.create(name="Launch", team=cls.team)
        for status in ("done", "todo", "todo", "review"):
            Issue.objects.create(title=f"Issue {status}", status=status, project=cls.project)

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse("admin:tasks_issue_changelist")

    def get(self, url=None, **kwargs):
        response = self.client.get(url or self.url, **kwargs)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()
