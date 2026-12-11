import importlib
import os
import sys

from fastapi.testclient import TestClient

from torfastapi.cli import main
from torfastapi.django import convert_django

EX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "django_sample")
GEN = ("main", "_django_compat", "_django_forms", "notes_views", "notes_models", "notes_forms")


def _app(out, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + os.path.join(str(out), "t.db"))
    ok, todo = convert_django(EX, str(out))
    for m in GEN:
        sys.modules.pop(m, None)
    monkeypatch.syspath_prepend(str(out))
    main_mod = importlib.import_module("main")
    return ok, todo, TestClient(main_mod.app), main_mod


def test_counts_and_report(tmp_path, monkeypatch):
    ok, todo, _, _ = _app(tmp_path, monkeypatch)
    assert (ok, todo) == (47, 1)
    rep = open(os.path.join(str(tmp_path), "MIGRATION.md"), encoding="utf-8").read()
    for s in ("django.contrib.messages", "csrf_token %} renders nothing", "DJANGO_SECRET_KEY", "login_required",
              "CsrfViewMiddleware", "notes/admin.py", "DATA_UPLOAD_MAX_MEMORY_SIZE: bodies larger than 1024"):
        assert s in rep, s


def test_function_views_and_templates(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    assert c.get("/").text.strip() == "<h1>Notes home</h1>"                     # TemplateView.as_view
    r = c.get("/api/hello/Taro/")
    assert r.status_code == 200 and r.text.strip() == "<p>Hello, Taro!</p>"       # render() + Jinja2
    assert c.get("/api/hello/<b>/").text.strip() == "<p>Hello, &lt;b&gt;!</p>"   # autoescape kept
    r = c.get("/api/ping/")
    assert r.text == "pong" and r.headers["content-type"].startswith("text/plain")
    assert c.post("/api/ping/").status_code == 405                              # @require_GET
    r = c.get("/old/", follow_redirects=False)                                  # RedirectView
    assert r.status_code == 302 and r.headers["location"] == "/api/notes/"


def test_models_crud(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    r = c.post("/api/notes/new/", json={"title": "buy milk", "priority": 2, "tag": "home"})
    assert r.status_code == 201
    first = r.json()
    assert first == {"id": 1, "title": "buy milk", "body": "", "done": False, "priority": 2, "tag": 1, "watchers": []}
    c.post("/api/notes/new/", json={"title": "write report", "priority": 5})
    c.post("/api/notes/new/", json={"title": "milk again"})
    d = c.get("/api/notes/").json()
    assert d["count"] == 3 and [n["title"] for n in d["notes"]] == ["write report", "buy milk", "milk again"]  # Meta.ordering
    assert c.get("/api/notes/?q=MILK").json()["count"] == 2                      # title__icontains
    assert c.get("/api/notes/?limit=1").json()["notes"][0]["title"] == "write report"
    assert c.get("/api/notes/1/").json()["tag_name"] == "home"                  # ForeignKey access
    assert c.put("/api/notes/1/", json={"done": True}).json()["done"] is True   # class view PUT
    assert c.get("/api/notes/?done=1").json()["count"] == 1
    assert c.get("/api/notes/milk/search/").json()["hits"] == [{"id": 1, "title": "buy milk"}, {"id": 3, "title": "milk again"}]
    page = c.get("/api/notes/1/page/").text                                     # {% for %}{% empty %} + forloop
    assert "1. milk again" in page and "2. write report" in page
    assert '<a href="/api/notes/">list</a>' in page and 'href="/static/notes/app.css"' in page   # url as / static
    assert c.get("/static/notes/app.css").text.startswith("body")
    assert '<a href="/api/notes/1/">json</a>' in page and '<a href="/api/archive/2026/">archive</a>' in page   # {% url %}
    assert c.get("/api/bytag/home/").json() == {"tag": "home", "titles": ["buy milk"]}   # tag__name + select_related
    assert c.get("/api/bytag/none/").json()["titles"] == []
    assert c.delete("/api/notes/2/").status_code == 204
    assert c.get("/api/notes/2/").status_code == 404                            # get_object_or_404
    assert c.delete("/api/notes/2/").status_code == 404                         # raise Http404
    assert c.patch("/api/notes/1/").status_code == 405                          # method not on the View


def test_errors_and_body_limit(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    assert c.post("/api/notes/new/", content=b"{bad", headers={"content-type": "application/json"}).status_code == 400
    assert c.post("/api/notes/new/", json={"title": ""}).status_code == 400
    assert c.post("/api/notes/new/", json={"title": "x" * 101}).status_code == 400
    assert c.get("/api/notes/abc/").status_code == 404                           # <int:pk> does not match
    assert c.get("/api/nothing/").status_code == 404
    r = c.post("/api/echo/", content=b"a" * 1024)
    assert r.status_code == 200 and r.json()["length"] == 1024                   # at the limit
    assert c.post("/api/echo/", content=b"a" * 1025).status_code == 400          # DATA_UPLOAD_MAX_MEMORY_SIZE
    assert c.get("/api/echo/", headers={"X-Agent": "t1"}).json()["agent"] == "t1"   # request.META["HTTP_X_AGENT"]


def test_post_form_reverse_reroute(tmp_path, monkeypatch):
    _, _, c, m = _app(tmp_path, monkeypatch)
    r = c.post("/api/tags/", data={"name": "work"})                              # request.POST
    assert r.status_code == 201 and r.json() == {"id": 1, "created": True}
    assert c.post("/api/tags/", data={"name": "work"}).status_code == 200
    assert c.post("/api/tags/", data={}).status_code == 400
    assert c.get("/api/tags/").json() == {"tags": ["work"]}
    assert c.delete("/api/tags/").status_code == 405                             # require_http_methods
    r = c.get("/api/go/7/", follow_redirects=False)                              # redirect("notes:detail", pk=..)
    assert r.status_code == 302 and r.headers["location"] == "/api/notes/7/"
    assert c.get("/api/archive/2026/").json() == {"archive": "2026", "count": 0}  # re_path named group
    assert c.get("/api/archive/26/").status_code == 404
    assert m._dj.reverse("notes:archive", args=["2025"]) == "/api/archive/2025/"


def test_not_converted_answer_501(tmp_path, monkeypatch):
    _, _, c, m = _app(tmp_path, monkeypatch)
    for p in ("/api/flash/",):
        r = c.get(p)
        assert r.status_code == 501 and "not converted" in r.json()["detail"]
    assert c.get("/api/raw/5/").text == "5"                                      # re_path unnamed group -> positional
    assert c.get("/api/raw/x/").status_code == 404
    r = c.get("/api/form/")                                                      # {% csrf_token %} renders nothing
    assert r.status_code == 200 and '<form method="post"><input name="name"></form>' in r.text
    r = c.get("/api/private/")                                                   # @login_required -> 501 until plugged in
    assert r.status_code == 501 and "login_required" in r.json()["detail"]
    m._dj.MIDDLEWARE["login_required"] = lambda request: None
    assert c.get("/api/private/").text == "secret"


def test_cli(tmp_path, capsys):
    assert main(["django", EX, "-o", str(tmp_path)]) == 0
    assert "47 routes translated, 1 TODO" in capsys.readouterr().err
    assert os.path.isfile(os.path.join(str(tmp_path), "MIGRATION.md"))


def test_dates_m2m_session_user(tmp_path, monkeypatch):
    _, _, c, m = _app(tmp_path, monkeypatch)
    for t, p in (("a", 1), ("b", 5), ("c", 9)):
        c.post("/api/notes/new/", json={"title": t, "priority": p})
    import datetime
    y = datetime.datetime.now().year
    assert c.get("/api/stats/?year=%d" % y).json() == {"year": y, "count": 3, "high_this_year": 2}   # __year, __gte, __range
    assert c.get("/api/stats/?year=1999").json()["count"] == 0
    r = c.post("/api/boards/", json={"name": "todo", "notes": [1, 3]})          # ManyToMany set()
    assert r.status_code == 201 and r.json() == {"id": 1, "notes": [3, 1]}
    assert c.post("/api/boards/", json={}).status_code == 400
    assert c.post("/api/boards/1/add/2/").json() == {"notes": [3, 2, 1]}         # add()
    assert c.post("/api/boards/1/add/2/").json() == {"notes": [3, 2, 1]}         # no duplicate
    assert c.post("/api/boards/1/add/99/").status_code == 404
    assert c.get("/api/boards/1/").json() == {"name": "todo", "notes": ["c", "b", "a"], "count": 3}
    assert c.get("/api/boards/9/").status_code == 404
    assert c.get("/api/boards/having/2/").json() == {"boards": ["todo"]}         # notes__id
    assert c.get("/api/boards/having/7/").json() == {"boards": []}
    assert c.get("/api/boards/having/7/?q=B").json() == {"boards": ["todo"]}     # notes__title__icontains
    assert c.get("/api/visits/").json() == {"visits": 1, "user": "AnonymousUser", "auth": False}   # session + user
    assert c.get("/api/visits/").json()["visits"] == 2
    assert c.get("/api/whoami/").json() == {"user": ""}
    class U:
        username = "taro"
        is_authenticated = True
    m._dj.USER_LOADER = lambda request: U()
    assert c.get("/api/whoami/").json() == {"user": "taro"}


def test_upload(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    r = c.post("/api/upload/", files={"file": ("a.txt", b"hello world", "text/plain")}, data={"x": "1"})
    assert r.status_code == 200 and r.json() == {"name": "a.txt", "size": 11, "type": "text/plain", "head": "hello", "chunks": 3}
    assert c.post("/api/upload/", data={"x": "1"}).status_code == 400
    big = c.post("/api/upload/", files={"file": ("b.bin", b"z" * 5000, "application/octet-stream")})
    assert big.status_code == 200 and big.json()["size"] == 5000      # files are not limited by DATA_UPLOAD_MAX_MEMORY_SIZE


def test_reverse_accessors(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    c.post("/api/notes/new/", json={"title": "a", "tag": "home", "priority": 1})
    c.post("/api/notes/new/", json={"title": "b", "tag": "home", "priority": 2})
    c.post("/api/notes/new/", json={"title": "c", "tag": "work"})
    assert c.get("/api/tags/home/notes/").json() == {"tag": "home", "notes": ["b", "a"], "count": 2}   # note_set
    assert c.get("/api/tags/zzz/notes/").status_code == 404
    c.post("/api/boards/", json={"name": "x", "notes": [1]})
    c.post("/api/boards/", json={"name": "y", "notes": [1, 2]})
    assert c.get("/api/notes/1/boards/").json() == {"boards": ["x", "y"]}       # related_name="boards"
    assert c.get("/api/notes/3/boards/").json() == {"boards": []}


def test_reverse_lookups(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    c.post("/api/notes/new/", json={"title": "milk", "tag": "home"})
    c.post("/api/notes/new/", json={"title": "report", "tag": "work"})
    c.post("/api/notes/new/", json={"title": "more milk", "tag": "shop"})
    assert c.get("/api/tags-used/?q=MILK").json() == {"tags": ["home", "shop"]}   # Tag.objects.filter(note__title__icontains=)
    assert c.get("/api/tags-used/?q=zzz").json() == {"tags": []}
    c.post("/api/boards/", json={"name": "x", "notes": [1, 2]})
    assert c.get("/api/boards/x/notes/").json() == {"notes": ["milk", "report"]}  # Note.objects.filter(boards__name=)
    assert c.get("/api/boards/y/notes/").json() == {"notes": []}


def test_self_m2m_regex_week_day(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    for t in ("milk", "Mail", "report"):
        c.post("/api/notes/new/", json={"title": t})
    assert c.post("/api/notes/1/link/2/").json() == {"note": [2], "other": [1]}   # symmetrical ManyToManyField("self")
    assert c.post("/api/notes/1/link/3/").json() == {"note": [2, 3], "other": [1]}
    assert c.post("/api/notes/1/link/9/").status_code == 404
    r = c.get("/api/match/", params={"re": "^m"}).json()
    assert r == {"titles": ["milk", "Mail"], "today": 3}                         # __iregex, __week_day
    assert c.get("/api/match/", params={"re": "t$"}).json()["titles"] == ["report"]


def test_forms(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    ok = {"name": "taro", "email": "t@example.com", "age": "30", "topic": "bug", "agree": "on"}
    r = c.post("/api/contact/", data=ok)
    assert r.status_code == 200 and r.json() == {"ok": {"name": "Taro", "email": "t@example.com", "age": 30, "topic": "bug", "agree": True}}
    r = c.post("/api/contact/", data={"name": "x" * 21, "email": "bad", "age": "-1", "topic": "zzz"})
    assert r.status_code == 400 and r.json() == {"errors": {
        "name": ["Ensure this value has at most 20 characters (it has 21)."],
        "email": ["Enter a valid email address."],
        "age": ["Ensure this value is greater than or equal to 0."],
        "topic": ["Select a valid choice. zzz is not one of the available choices."],
        "agree": ["This field is required."]}}
    assert c.post("/api/contact/", data=dict(ok, name="admin")).json() == {"errors": {"name": ["This name is reserved."]}}
    assert c.post("/api/contact/", data=dict(ok, age="")).json() == {"errors": {"__all__": ["Bug reports need an age (test rule)."]}}
    assert c.post("/api/contact/", data=dict(ok, age="1.5")).json() == {"errors": {"age": ["Enter a whole number."],
                                                                       "__all__": ["Bug reports need an age (test rule)."]}}  # clean() runs too, as in Django
    c.post("/api/notes/new/", json={"title": "seed", "tag": "home"})
    r = c.post("/api/form/note/", json={"title": "via form", "priority": "4", "tag": 1})
    assert r.status_code == 201 and r.json() == {"id": 2, "title": "via form", "body": "", "done": False, "priority": 4, "tag": 1}
    r = c.post("/api/form/note/", json={"title": "", "priority": "x", "tag": 99})
    assert r.status_code == 400 and r.json() == {"errors": {
        "title": ["This field is required."],                                   # body has blank=True
        "priority": ["Enter a whole number."],
        "tag": ["Select a valid choice. That choice is not one of the available choices."]}}
    r = c.post("/api/form/note/2/", json={"title": "edited", "body": "b", "priority": 1, "done": True, "tag": 1})
    assert r.status_code == 200 and r.json() == {"id": 2, "title": "edited", "body": "b", "done": True, "priority": 1, "tag": 1}
    assert c.post("/api/form/note/2/", json={"title": "x", "priority": 1}).json() == {"errors": {"tag": ["This field is required."]}}
    assert c.post("/api/form/note/9/", json={}).status_code == 404


def test_storage_and_form_html(tmp_path, monkeypatch):
    monkeypatch.setenv("DJANGO_MEDIA_ROOT", str(tmp_path / "media"))
    _, _, c, _ = _app(tmp_path, monkeypatch)
    r = c.post("/api/store/", files={"file": ("a.txt", b"hello world", "text/plain")})
    assert r.json() == {"path": "uploads/a.txt", "size": 11, "url": "/media/uploads/a.txt", "head": "hello"}
    assert (tmp_path / "media" / "uploads" / "a.txt").read_bytes() == b"hello world"
    r2 = c.post("/api/store/", files={"file": ("a.txt", b"second", "text/plain")}).json()   # name taken -> new name
    assert r2["path"].startswith("uploads/a_") and r2["path"].endswith(".txt") and r2["size"] == 6
    bad = c.post("/api/store/", files={"file": ("x.txt", b"x", "text/plain")}, data={"as": "../../evil.txt"})
    assert bad.status_code == 400 and not (tmp_path / "evil.txt").exists()                  # path traversal refused
    assert c.post("/api/store/", data={"x": "1"}).status_code == 400
    page = c.get("/api/contact/page/").text
    assert '<p><label for="id_name">Name:</label> <input type="text" name="name" maxlength="20" required id="id_name"></p>' in page
    assert '<option value="idea" selected>Idea</option>' in page
    page = c.post("/api/contact/page/", data={"name": "<b>", "email": "bad"}).text
    assert '<ul class="errorlist"><li>Enter a valid email address.</li></ul>' in page
    assert 'value="&lt;b&gt;"' in page and 'value="<b>"' not in page                       # escaped
    assert 'class="ok"' not in page
    ok = c.post("/api/contact/page/", data={"name": "a", "email": "a@b.cd", "topic": "idea", "agree": "on"}).text
    assert 'class="ok"' in ok


def test_cache(tmp_path, monkeypatch):
    import time
    _, _, c, _ = _app(tmp_path, monkeypatch)
    assert c.get("/api/cached/").json() == {"hits": 1, "short": None, "missing": "made"}
    assert c.get("/api/cached/?ttl=0.3").json() == {"hits": 2, "short": "x", "missing": "made"}
    time.sleep(0.4)
    assert c.get("/api/cached/").json()["short"] is None                    # expired
    assert c.get("/api/cached/?ttl=0").json()["short"] is None              # timeout 0 = not stored


def test_send_mail(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    r = c.post("/api/mail/", data={"subject": "Hello"})
    assert r.json() == {"sent": 1, "outbox": 1, "subject": "Hello", "from": "noreply@example.com"}
    assert c.post("/api/mail/", data={"subject": "a\nBcc: x@evil.test"}).status_code == 400   # header injection
    assert c.post("/api/mail/", data={"subject": "ok"}).json()["outbox"] == 2


def test_file_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("DJANGO_MEDIA_ROOT", str(tmp_path / "media"))
    _, _, c, _ = _app(tmp_path, monkeypatch)
    r = c.post("/api/attach/", data={"title": "spec"}, files={"file": ("a b.txt", b"hello", "text/plain")})
    assert r.status_code == 201 and r.json() == {"id": 1, "title": "spec", "file": "docs/a b.txt", "url": "/media/docs/a%20b.txt", "size": 5}
    assert (tmp_path / "media" / "docs" / "a b.txt").read_bytes() == b"hello"
    assert c.post("/api/attach/", data={"title": "x"}).json() == {"errors": {"file": ["This field is required."]}}
    r = c.post("/api/attach/", data={"title": "x"}, files={"file": ("e.txt", b"", "text/plain")})
    assert r.json() == {"errors": {"file": ["The submitted file is empty."]}}
    r = c.post("/api/attach/", data={"title": "y"}, files={"file": ("n" * 120 + ".txt", b"z", "text/plain")})
    assert r.status_code == 400 and r.json()["errors"]["file"] == ["Ensure this filename has at most 100 characters (it has 124)."]
    r = c.post("/api/upload-check/", files={"doc": ("short.txt", b"abc", "text/plain")})
    assert r.json() == {"name": "short.txt", "size": 3}
    r = c.post("/api/upload-check/", files={"doc": ("much-too-long.txt", b"abc", "text/plain")})
    assert r.json() == {"errors": {"doc": ["Ensure this filename has at most 12 characters (it has 17)."]}}


def test_field_file(tmp_path, monkeypatch):
    monkeypatch.setenv("DJANGO_MEDIA_ROOT", str(tmp_path / "media"))
    _, _, c, _ = _app(tmp_path, monkeypatch)
    c.post("/api/attach/", data={"title": "t"}, files={"file": ("h.txt", b"hello!", "text/plain")})
    assert c.get("/api/attach/1/").json() == {"id": 1, "file": "docs/h.txt", "url": "/media/docs/h.txt", "head": "hello"}
    assert c.get("/api/attach/1/?drop=1").json() == {"id": 1, "file": None}          # FieldFile.delete()
    assert not (tmp_path / "media" / "docs" / "h.txt").exists()
    assert c.get("/api/attach/1/").json() == {"id": 1, "file": None}                  # saved as ''
    assert c.get("/api/attach/9/").status_code == 404


def test_modelform_m2m(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    for t in ("a", "b", "c"):
        c.post("/api/notes/new/", json={"title": t})
    r = c.post("/api/form/board/", json={"name": "work", "notes": [1, "3"]})
    assert r.json() == {"id": 1, "name": "WORK", "notes": [1, 3]}
    r = c.post("/api/form/board/", data={"name": "home", "notes": ["2", "3"]})          # form data, repeated key
    assert sorted(r.json()["notes"]) == [2, 3]
    assert c.post("/api/form/board/1/", json={"name": "w2", "notes": [2]}).json()["notes"] == [2]
    assert c.post("/api/form/board/", json={"name": "x", "notes": [99]}).json() == {
        "errors": {"notes": ["Select a valid choice. 99 is not one of the available choices."]}}
    assert c.post("/api/form/board/", json={"name": "x", "notes": "1"}).json() == {"errors": {"notes": ["Enter a list of values."]}}
    assert c.post("/api/form/board/", json={"name": "x", "notes": ["z"]}).json() == {
        "errors": {"notes": ["\u201cz\u201d is not a valid value."]}}
    assert c.post("/api/form/board/", json={"name": "x"}).json() == {"errors": {"notes": ["This field is required."]}}


def test_m2m_through(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    for t in ("a", "b"):
        c.post("/api/notes/new/", json={"title": t})
    r = c.post("/api/notes/1/join/", data={"name": "ann", "role": "editor"})
    assert r.json() == {"person": "ann", "notes": [1], "people": ["ann"], "roles": ["editor"], "editors": [1]}
    r = c.post("/api/notes/1/join/", data={"name": "bob"})
    assert r.json()["people"] == ["ann", "bob"] and r.json()["roles"] == ["editor", "reader"]
    assert c.post("/api/notes/1/join/", data={"name": "ann", "role": "x"}).json()["roles"] == ["editor", "reader"]  # no duplicate
    assert c.post("/api/notes/9/join/", data={"name": "ann"}).status_code == 404


def test_formset(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    mf = {"form-TOTAL_FORMS": "3", "form-INITIAL_FORMS": "0"}
    r = c.post("/api/form/lines/", data=dict(mf, **{"form-0-item": "pen", "form-0-qty": "2",
                                                  "form-1-item": "ink", "form-1-qty": "3", "form-1-DELETE": "on"}))
    assert r.json() == {"lines": [{"item": "pen", "qty": 2}], "total": 2}          # extra form 2 left empty
    r = c.post("/api/form/lines/", data={"form-0-item": "pen"})
    assert r.status_code == 400 and r.json()["non_form"][0].startswith(
        "ManagementForm data is missing or has been tampered with. Missing fields: form-TOTAL_FORMS, form-INITIAL_FORMS.")
    r = c.post("/api/form/lines/", data=dict(mf, **{"form-0-item": "pen", "form-0-qty": "0"}))
    assert r.json()["errors"][0] == {"qty": ["Ensure this value is greater than or equal to 1."]}
    r = c.post("/api/form/lines/", data=dict(mf))
    assert r.json()["errors"][0] == {"item": ["This field is required."], "qty": ["This field is required."]}  # min_num form
    many = {"form-TOTAL_FORMS": "4", "form-INITIAL_FORMS": "0"}
    for i in range(4):
        many["form-%d-item" % i], many["form-%d-qty" % i] = "x", "1"
    assert c.post("/api/form/lines/", data=many).json()["non_form"] == ["Please submit at most 3 forms."]
    huge = {"form-TOTAL_FORMS": "999999", "form-INITIAL_FORMS": "0"}       # capped by absolute_max (2000)
    assert c.post("/api/form/lines/", data=huge).status_code == 400


def test_model_formset(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    html = c.get("/api/form/tags/").text
    assert 'name="form-TOTAL_FORMS"' in html and 'value="1"' in html and 'name="form-0-name"' in html
    r = c.post("/api/form/tags/", data={"form-TOTAL_FORMS": "1", "form-INITIAL_FORMS": "0", "form-0-name": "work"})
    assert r.json() == {"saved": ["work"], "deleted": [], "tags": ["work"]}
    c.post("/api/form/tags/", data={"form-TOTAL_FORMS": "1", "form-INITIAL_FORMS": "0", "form-0-name": "home"})
    r = c.post("/api/form/tags/", data={"form-TOTAL_FORMS": "3", "form-INITIAL_FORMS": "2",
                                        "form-0-id": "1", "form-0-name": "office",
                                        "form-1-id": "2", "form-1-name": "home", "form-1-DELETE": "on",
                                        "form-2-name": ""})
    assert r.json() == {"saved": ["office"], "deleted": ["home"], "tags": ["office"]}
    r = c.post("/api/form/tags/", data={"form-TOTAL_FORMS": "1", "form-INITIAL_FORMS": "1", "form-0-id": "77", "form-0-name": "z"})
    assert r.status_code == 400 and r.json()["errors"][0]["id"] == [
        "Select a valid choice. That choice is not one of the available choices."]


def test_inline_formset(tmp_path, monkeypatch):
    _, _, c, _ = _app(tmp_path, monkeypatch)
    c.post("/api/form/tags/", data={"form-TOTAL_FORMS": "2", "form-INITIAL_FORMS": "0", "form-0-name": "home", "form-1-name": "work"})
    mf = {"note_set-TOTAL_FORMS": "2", "note_set-INITIAL_FORMS": "0"}
    r = c.post("/api/form/tags/1/notes/", data=dict(mf, **{"note_set-0-title": "milk", "note_set-0-priority": "1",
                                                          "note_set-1-title": "eggs", "note_set-1-priority": "2"}))
    assert r.json() == {"prefix": "note_set", "notes": ["milk", "eggs"]}
    r = c.post("/api/form/tags/1/notes/", data={"note_set-TOTAL_FORMS": "3", "note_set-INITIAL_FORMS": "2",
                                                "note_set-0-id": "2", "note_set-0-title": "eggs", "note_set-0-priority": "2",
                                                "note_set-0-DELETE": "on",
                                                "note_set-1-id": "1", "note_set-1-title": "oat milk", "note_set-1-priority": "1",
                                                "note_set-2-title": "", "note_set-2-priority": ""})
    assert r.json()["notes"] == ["oat milk"]
    r = c.post("/api/form/tags/2/notes/", data={"note_set-TOTAL_FORMS": "1", "note_set-INITIAL_FORMS": "1",
                                                "note_set-0-id": "1", "note_set-0-title": "steal", "note_set-0-priority": "1"})
    assert r.status_code == 400                                   # a child of another parent is not editable
    assert c.post("/api/form/tags/9/notes/", data=mf).status_code == 404
