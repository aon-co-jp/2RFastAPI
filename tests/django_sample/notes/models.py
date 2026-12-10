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
    watchers = models.ManyToManyField(Tag, related_name="watched")

    class Meta:
        ordering = ["-priority", "id"]

    def __str__(self):
        return self.title
