import random
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from tasks.models import Comment, Issue, Label, Project, Team

VERBS = ["Draft", "Review", "Launch", "Update", "Fix", "Plan", "Archive", "Test"]
NOUNS = ["landing page", "sign-up form", "search page", "API docs", "budget", "newsletter"]


class Command(BaseCommand):
    help = "Fill the demo with sample data and an admin/admin superuser."

    def add_arguments(self, parser):
        parser.add_argument("--issues", type=int, default=120)

    def handle(self, *, issues, **options):
        rng = random.Random(1)
        User = get_user_model()
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", password="admin")
        users = [User.objects.get(username="admin")]
        users += [User.objects.get_or_create(username=n)[0] for n in ("robin", "sam", "alex")]
        teams = [Team.objects.get_or_create(name=n)[0] for n in ("Design", "Platform", "Support")]
        for name in ("Bug", "Copy", "Design", "Docs", "Research"):
            Label.objects.get_or_create(name=name)
        projects = [
            Project.objects.get_or_create(
                name=f"{season} {kind}", defaults={"team": rng.choice(teams)}
            )[0]
            for season in ("Spring", "Autumn")
            for kind in ("launch", "refresh", "migration")
        ]
        today = timezone.localdate()
        for project, days in zip(projects[:-1], (-60, -20, -5, 15, 45), strict=True):
            if project.starts is None:
                project.starts = today + timedelta(days=days)
                project.save()
        created = Issue.objects.bulk_create(
            Issue(
                title=f"{rng.choice(VERBS)} {rng.choice(NOUNS)}",
                status=rng.choice(Issue.Status.values),
                priority=rng.choice(Issue.Priority.values),
                project=rng.choice([None, *projects]),
                assignee=rng.choice([None, *users]),
                due=today + timedelta(days=rng.randint(-10, 40)),
                blocked=rng.random() < 0.15,
            )
            for _ in range(issues)
        )
        remarks = ["Waiting for the final assets.", "Looks good to me.", "Can we move the date?"]
        Comment.objects.bulk_create(
            Comment(issue=issue, author=rng.choice(users), text=rng.choice(remarks))
            for issue in created
            for _ in range(rng.randint(0, 4))
        )
        self.stdout.write(
            self.style.SUCCESS(f"Created {issues} issues. Log in with admin / admin.")
        )
