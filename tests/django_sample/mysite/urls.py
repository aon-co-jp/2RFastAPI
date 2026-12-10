from django.urls import include, path
from django.views.generic import RedirectView, TemplateView

urlpatterns = [
    path("", TemplateView.as_view(template_name="notes/home.html"), name="home"),
    path("old/", RedirectView.as_view(url="/api/notes/")),
    path("api/", include("notes.urls")),
]
