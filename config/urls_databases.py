"""
URLs for the public spreadsheet databases subdomain (settings.DATABASES_SUBDOMAIN_BASE_URL).
Every page takes an optional ?channel= (default: published), like the RUSH website.
"""

from django.urls import path

from rush import views

urlpatterns = [
    path("", views.spreadsheet_database_index_view, name="spreadsheet_database_index"),
    path("<str:slug>", views.spreadsheet_database_view, name="spreadsheet_database"),
    path("<str:slug>/search", views.spreadsheet_database_search_view, name="spreadsheet_database_search"),
    path("<str:slug>/report", views.spreadsheet_database_report_view, name="spreadsheet_database_report"),
]
