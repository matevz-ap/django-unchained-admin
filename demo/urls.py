from django.contrib import admin
from django.urls import path

admin.site.site_header = "Unchained"
admin.site.site_title = "Unchained"
admin.site.index_title = "Home"

urlpatterns = [path("admin/", admin.site.urls)]
