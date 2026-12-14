from urllib.parse import urlsplit

from django.conf import settings


class DatabasesSubdomainMiddleware:
    """
    Serve requests for the spreadsheet databases subdomain (the host of
    settings.DATABASES_SUBDOMAIN_BASE_URL) from config/urls_databases.py, so that host only
    exposes the public database pages and never the admin site or GraphQL.
    """

    URLCONF = "config.urls_databases"

    def __init__(self, get_response):
        self.get_response = get_response
        self.host = urlsplit(settings.DATABASES_SUBDOMAIN_BASE_URL).hostname

    def __call__(self, request):
        if request.get_host().split(":")[0] == self.host:
            request.urlconf = self.URLCONF
        return self.get_response(request)
