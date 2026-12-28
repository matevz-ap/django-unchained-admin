from django.conf import settings
from django.db import models


class Team(models.Model):
    name = models.CharField(max_length=80)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Label(models.Model):
    name = models.CharField(max_length=40)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Project(models.Model):
    name = models.CharField(max_length=80)
    team = models.ForeignKey(Team, models.CASCADE, related_name="projects")
    starts = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Issue(models.Model):
    class Status(models.TextChoices):
        TODO = "todo", "Todo"
        REVIEW = "review", "In review"
        RUNNING = "running", "In progress"
        DONE = "done", "Done"
        REPORTED = "reported", "Reported"

    class Priority(models.IntegerChoices):
        LOW = 1
        MEDIUM = 2
        HIGH = 3
        URGENT = 4

    title = models.CharField(max_length=200)
    status = models.CharField(max_length=20, choices=Status, default=Status.TODO, db_index=True)
    priority = models.PositiveSmallIntegerField(choices=Priority, default=Priority.MEDIUM)
    team = models.ForeignKey(Team, models.SET_NULL, null=True, blank=True)
    project = models.ForeignKey(Project, models.SET_NULL, null=True, blank=True)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True)
    labels = models.ManyToManyField(Label, blank=True)
    region = models.CharField(max_length=2, blank=True)
    due = models.DateField(null=True, blank=True)
    remind_at = models.DateTimeField(null=True, blank=True)
    blocked = models.BooleanField(default=False, help_text="Waiting on someone else.")
    description = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class Comment(models.Model):
    issue = models.ForeignKey(Issue, models.CASCADE, related_name="comments")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, models.CASCADE)
    text = models.CharField(max_length=500)

    def __str__(self):
        return self.text[:40]
