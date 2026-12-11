import json

from django.core.cache import cache
from django.contrib import messages
from django.core import mail
from django.core.mail import BadHeaderError, send_mail
from django.core.files.storage import default_storage

from django.contrib.auth.decorators import login_required
from django.forms.models import model_to_dict
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .forms import AttachmentForm, BoardForm, ContactForm, LineFormSet, NoteForm, TagFormSet, TagNoteFormSet, UploadForm
from .models import Attachment, Board, Membership, Note, Person, Tag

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
    year = int(request.GET.get("year", "2026"))
    return JsonResponse({
        "year": year,
        "count": Note.objects.filter(created__year=year).count(),
        "high_this_year": Note.objects.filter(created__year__gte=year, priority__range=(3, 9)).count(),
    })


@csrf_exempt
@require_POST
def board_create(request):
    data = json.loads(request.body or b"{}")
    if not data.get("name"):
        return JsonResponse({"error": "name required"}, status=400)
    board = Board.objects.create(name=data["name"])
    board.notes.set(Note.objects.filter(pk__in=data.get("notes", [])))
    return JsonResponse({"id": board.pk, "notes": list(board.notes.values_list("id", flat=True))}, status=201)


def board_detail(request, pk):
    board = get_object_or_404(Board, pk=pk)
    return JsonResponse({"name": board.name, "notes": [n.title for n in board.notes.all()], "count": board.notes.count()})


@csrf_exempt
@require_POST
def board_add_note(request, pk, note):
    board = get_object_or_404(Board, pk=pk)
    board.notes.add(get_object_or_404(Note, pk=note))
    return JsonResponse({"notes": list(board.notes.values_list("id", flat=True))})


def boards_having(request, note):
    names = Board.objects.filter(notes__id=note).values_list("name", flat=True)
    q = request.GET.get("q")
    if q:
        names = Board.objects.filter(notes__title__icontains=q).values_list("name", flat=True)
    return JsonResponse({"boards": list(names)})


def visits(request):
    n = request.session.get("visits", 0) + 1
    request.session["visits"] = n
    return JsonResponse({"visits": n, "user": str(request.user), "auth": request.user.is_authenticated})


@csrf_exempt
def upload(request):
    f = request.FILES.get("file")
    if f is None:
        return JsonResponse({"error": "file required"}, status=400)
    head = f.read(5)
    return JsonResponse({"name": f.name, "size": f.size, "type": f.content_type, "head": head.decode("latin-1"),
                         "chunks": sum(1 for _ in f.chunks(4))})


@csrf_exempt
def store(request):
    f = request.FILES.get("file")
    if f is None:
        return JsonResponse({"error": "file required"}, status=400)
    path = default_storage.save("uploads/" + request.POST.get("as", f.name), f)
    with default_storage.open(path) as fh:
        head = fh.read(5).decode("latin-1")
    return JsonResponse({"path": path, "size": default_storage.size(path), "url": default_storage.url(path), "head": head})


def contact_page(request):
    form = ContactForm(request.POST) if request.method == "POST" else ContactForm(initial={"topic": "idea"})
    return render(request, "notes/contact.html", {"form": form, "ok": request.method == "POST" and form.is_valid()})


def cached(request):
    cache.add("hits", 0, timeout=None)
    hits = cache.incr("hits")
    if request.GET.get("ttl"):
        cache.set("short", "x", timeout=float(request.GET["ttl"]))
    return JsonResponse({"hits": hits, "short": cache.get("short"), "missing": cache.get_or_set("lazy", lambda: "made")})


@csrf_exempt
@require_POST
def mail_view(request):
    try:
        n = send_mail(request.POST.get("subject", "hi"), "body", None, [request.POST.get("to", "b@example.com")])
    except BadHeaderError:
        return JsonResponse({"error": "bad header"}, status=400)
    last = mail.outbox[-1] if mail.outbox else None
    return JsonResponse({"sent": n, "outbox": len(mail.outbox), "subject": last["Subject"], "from": last["From"]})


def flash(request):
    messages.success(request, "saved")
    return redirect("/")


def tag_notes(request, name):
    tag = get_object_or_404(Tag, name=name)
    return JsonResponse({"tag": tag.name, "notes": [n.title for n in tag.note_set.all()], "count": tag.note_set.count()})


def tags_used(request):
    q = request.GET.get("q", "")
    names = Tag.objects.filter(note__title__icontains=q).order_by("name").values_list("name", flat=True)
    return JsonResponse({"tags": list(names)})


def notes_on_board(request, name):
    titles = Note.objects.filter(boards__name=name).values_list("title", flat=True)
    return JsonResponse({"notes": list(titles)})


def note_boards(request, pk):
    note = get_object_or_404(Note, pk=pk)
    return JsonResponse({"boards": list(note.boards.values_list("name", flat=True))})


@csrf_exempt
@require_POST
def link(request, pk, other):
    note = get_object_or_404(Note, pk=pk)
    note.watchers.add(get_object_or_404(Note, pk=other))
    back = get_object_or_404(Note, pk=other)
    return JsonResponse({"note": sorted(note.watchers.values_list("id", flat=True)),
                         "other": sorted(back.watchers.values_list("id", flat=True))})


def match(request):
    import datetime
    rx = request.GET.get("re", "")
    wd = datetime.date.today().isoweekday() % 7 + 1
    return JsonResponse({"titles": list(Note.objects.filter(title__iregex=rx).order_by("id").values_list("title", flat=True)),
                         "today": Note.objects.filter(created__week_day=wd).count()})


@csrf_exempt
@require_POST
def contact(request):
    form = ContactForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors}, status=400)
    return JsonResponse({"ok": form.cleaned_data})


@csrf_exempt
@require_POST
def note_form(request, pk=None):
    note = get_object_or_404(Note, pk=pk) if pk else None
    form = NoteForm(json.loads(request.body or b"{}"), instance=note)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors}, status=400)
    obj = form.save()
    return JsonResponse(model_to_dict(obj, exclude=["watchers"]), status=200 if pk else 201)


@csrf_exempt
@require_POST
def attach(request):
    form = AttachmentForm(request.POST, request.FILES)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors}, status=400)
    obj = form.save()
    return JsonResponse({"id": obj.id, "title": obj.title, "file": obj.file.name, "url": obj.file.url,
                         "size": obj.file.size}, status=201)


def attachment(request, pk):
    obj = get_object_or_404(Attachment, pk=pk)
    if request.GET.get("drop"):
        obj.file.delete()
    if not obj.file:
        return JsonResponse({"id": obj.id, "file": None})
    with obj.file.open() as fh:
        head = fh.read(5).decode()
    return JsonResponse({"id": obj.id, "file": obj.file.name, "url": obj.file.url, "head": head})


@csrf_exempt
@require_POST
def upload_check(request):
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors}, status=400)
    return JsonResponse({"name": form.cleaned_data["doc"].name, "size": form.cleaned_data["doc"].size})


@csrf_exempt
@require_POST
def board_form(request, pk=None):
    board = get_object_or_404(Board, pk=pk) if pk else None
    data = json.loads(request.body) if request.content_type == "application/json" else request.POST
    form = BoardForm(data, instance=board)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors}, status=400)
    obj = form.save(commit=False)
    obj.name = obj.name.upper()
    obj.save()
    form.save_m2m()
    return JsonResponse({"id": obj.id, "name": obj.name, "notes": list(obj.notes.values_list("id", flat=True))})


@csrf_exempt
@require_POST
def join(request, pk):
    person, _ = Person.objects.get_or_create(name=request.POST.get("name", "ann"))
    note = get_object_or_404(Note, pk=pk)
    person.notes.add(note, through_defaults={"role": request.POST.get("role", "reader")})
    roles = list(Membership.objects.filter(note=note).order_by("id").values_list("role", flat=True))
    return JsonResponse({"person": person.name, "notes": list(person.notes.values_list("id", flat=True)),
                         "people": list(note.people.values_list("name", flat=True)), "roles": roles,
                         "editors": list(Note.objects.filter(people__name=person.name).values_list("id", flat=True))})


@csrf_exempt
@require_POST
def lines(request):
    formset = LineFormSet(request.POST)
    if not formset.is_valid():
        return JsonResponse({"errors": formset.errors, "non_form": formset.non_form_errors()}, status=400)
    kept = [f.cleaned_data for f in formset if f.cleaned_data and f not in formset.deleted_forms]
    return JsonResponse({"lines": [{"item": d["item"], "qty": d["qty"]} for d in kept],
                         "total": sum(d["qty"] for d in kept)})


@csrf_exempt
def tags_formset(request):
    if request.method == "GET":
        return HttpResponse(str(TagFormSet(queryset=Tag.objects.order_by("id"))))
    formset = TagFormSet(request.POST, queryset=Tag.objects.order_by("id"))
    if not formset.is_valid():
        return JsonResponse({"errors": formset.errors, "non_form": formset.non_form_errors()}, status=400)
    saved = formset.save()
    return JsonResponse({"saved": [t.name for t in saved], "deleted": [t.name for t in formset.deleted_objects],
                         "tags": list(Tag.objects.order_by("id").values_list("name", flat=True))})


@csrf_exempt
@require_POST
def tag_notes_formset(request, pk):
    tag = get_object_or_404(Tag, pk=pk)
    formset = TagNoteFormSet(request.POST, instance=tag)
    if not formset.is_valid():
        return JsonResponse({"errors": formset.errors, "non_form": formset.non_form_errors()}, status=400)
    formset.save()
    return JsonResponse({"prefix": formset.prefix, "notes": list(tag.note_set.order_by("id").values_list("title", flat=True))})
