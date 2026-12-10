import json

from django.contrib.auth.decorators import login_required
from django.forms.models import model_to_dict
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import Note, Tag

MAX_TITLE = 100


def hello(request, name):
    return render(request, "notes/hello.html", {"name": name})


@require_GET
def ping(request):
    return HttpResponse("pong", content_type="text/plain")


@require_GET
def note_list(request):
    qs = Note.objects.all()
    if request.GET.get("done") is not None:
        qs = qs.filter(done=request.GET.get("done") == "1")
    q = request.GET.get("q")
    if q:
        qs = qs.filter(title__icontains=q)
    limit = int(request.GET.get("limit", "50"))
    return JsonResponse({"count": qs.count(), "notes": [model_to_dict(n) for n in qs[:limit]]})


@csrf_exempt
@require_POST
def note_create(request):
    try:
        data = json.loads(request.body)
    except ValueError:
        return HttpResponseBadRequest("invalid JSON")
    title = (data.get("title") or "").strip()
    if not title or len(title) > MAX_TITLE:
        return JsonResponse({"error": "title is required (1-%d chars)" % MAX_TITLE}, status=400)
    tag = None
    if data.get("tag"):
        tag, _ = Tag.objects.get_or_create(name=data["tag"])
    note = Note.objects.create(title=title, body=data.get("body", ""), priority=int(data.get("priority", 0)), tag=tag)
    return JsonResponse(model_to_dict(note), status=201)


class NoteView(View):
    fields = ("title", "body", "done", "priority")

    def get(self, request, pk):
        note = get_object_or_404(Note, pk=pk)
        out = model_to_dict(note)
        out["tag_name"] = note.tag.name if note.tag else None
        return JsonResponse(out)

    def put(self, request, pk):
        note = get_object_or_404(Note, pk=pk)
        try:
            data = json.loads(request.body)
        except ValueError:
            return JsonResponse({"error": "invalid JSON"}, status=400)
        for k in self.fields:
            if k in data:
                setattr(note, k, data[k])
        note.save()
        return JsonResponse(model_to_dict(note))

    def delete(self, request, pk):
        deleted, _ = Note.objects.filter(pk=pk).delete()
        if not deleted:
            raise Http404("no such note")
        return HttpResponse(status=204)


def note_page(request, pk):
    note = get_object_or_404(Note, pk=pk)
    others = Note.objects.exclude(pk=pk).order_by("title")
    return render(request, "notes/page.html", {"note": note, "others": others})


def search(request, word):
    hits = Note.objects.filter(title__icontains=word).values("id", "title")
    return JsonResponse({"word": word, "hits": list(hits)})


def form_page(request):
    return render(request, "notes/form.html", {})


@require_http_methods(["GET", "POST"])
def tags(request):
    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        if not name:
            return JsonResponse({"error": "name required"}, status=400)
        tag, created = Tag.objects.get_or_create(name=name)
        return JsonResponse({"id": tag.pk, "created": created}, status=201 if created else 200)
    return JsonResponse({"tags": list(Tag.objects.values_list("name", flat=True))})


@csrf_exempt
def echo(request):
    return JsonResponse({
        "method": request.method,
        "agent": request.META.get("HTTP_X_AGENT", "none"),
        "length": len(request.body),
        "path": request.path,
    })


def whoami(request):
    return JsonResponse({"user": request.user.username})


@login_required
def private(request):
    return HttpResponse("secret")


def go(request, pk):
    return redirect("notes:detail", pk=pk)


def archive(request, year):
    n = Note.objects.filter(priority__gte=0).count()
    return JsonResponse({"archive": year, "count": n})


def raw_number(request, n):
    return HttpResponse(n)


def by_tag(request, name):
    qs = Note.objects.select_related("tag").filter(tag__name=name)
    return JsonResponse({"tag": name, "titles": [n.title for n in qs]})


def stats(request):
    return JsonResponse({"this_year": Note.objects.filter(created__year=2026).count()})
