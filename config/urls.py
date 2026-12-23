from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("healthz", lambda request: HttpResponse("ok", content_type="text/plain"), name="healthz"),
    path("", include("people.urls")),
    path("", include("papers.urls")),
    path("", include("sittings.urls")),
]
