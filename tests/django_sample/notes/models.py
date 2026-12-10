from django.db import models


class Tag(models.Model):
    name = models.CharField(max_length=30, unique=True)

    def __str__(self):
        return self.name


class Note(models.Model):
    title = models.CharField(max_length=100)
    body = models.TextField(blank=True)
    done = models.BooleanField(default=False)
    priority = models.IntegerField(default=0)
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, null=True)
    created = models.DateTimeField(auto_now_add=True)
    watchers = models.ManyToManyField("self")

    class Meta:
        ordering = ["-priority", "id"]

    def __str__(self):
        return self.title


class Board(models.Model):
    name = models.CharField(max_length=50)
    notes = models.ManyToManyField(Note, related_name="boards")


class Attachment(models.Model):
    title = models.CharField(max_length=40)
    file = models.FileField(upload_to="docs/")


class Person(models.Model):
    name = models.CharField(max_length=40)
    notes = models.ManyToManyField(Note, through="Membership", related_name="people")


class Membership(models.Model):
    person = models.ForeignKey(Person, on_delete=models.CASCADE)
    note = models.ForeignKey(Note, on_delete=models.CASCADE)
    role = models.CharField(max_length=20, default="reader")
