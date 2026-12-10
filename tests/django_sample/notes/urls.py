from django.urls import path, re_path

from . import views
from .views import NoteView

app_name = "notes"

urlpatterns = [
    path("hello/<str:name>/", views.hello, name="hello"),
    path("ping/", views.ping),
    path("notes/", views.note_list, name="list"),
    path("notes/new/", views.note_create, name="create"),
    path("notes/<int:pk>/", NoteView.as_view(), name="detail"),
    path("notes/<int:pk>/page/", views.note_page),
    path("notes/<slug:word>/search/", views.search),
    path("form/", views.form_page),
    path("tags/", views.tags),
    path("bytag/<str:name>/", views.by_tag),
    path("stats/", views.stats),
    path("boards/", views.board_create),
    path("boards/<int:pk>/", views.board_detail),
    path("boards/<int:pk>/add/<int:note>/", views.board_add_note),
    path("boards/having/<int:note>/", views.boards_having),
    path("visits/", views.visits),
    path("upload/", views.upload),
    path("store/", views.store),
    path("tags/<str:name>/notes/", views.tag_notes),
    path("notes/<int:pk>/boards/", views.note_boards),
    path("tags-used/", views.tags_used),
    path("notes/<int:pk>/link/<int:other>/", views.link),
    path("match/", views.match),
    path("contact/", views.contact),
    path("contact/page/", views.contact_page),
    path("cached/", views.cached),
    path("mail/", views.mail_view),
    path("flash/", views.flash),
    path("attach/", views.attach),
    path("attach/<int:pk>/", views.attachment),
    path("upload-check/", views.upload_check),
    path("form/note/", views.note_form),
    path("form/note/<int:pk>/", views.note_form),
    path("boards/<str:name>/notes/", views.notes_on_board),
    path("echo/", views.echo),
    path("whoami/", views.whoami),
    path("private/", views.private),
    path("go/<int:pk>/", views.go),
    re_path(r"^archive/(?P<year>[0-9]{4})/$", views.archive, name="archive"),
    re_path(r"^raw/(\d+)/$", views.raw_number),
]
