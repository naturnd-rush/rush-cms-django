from rush.models import Channel
from django.http import Http404
from django.http import HttpRequest
from dataclasses import dataclass

from rush.models.spreadsheet_database import SpreadsheetDatabase

"""
Utility module to navigate requests that specify a *single* channel.
"""

def get_request_channel(request: HttpRequest) -> Channel | None:
    name = request.GET.get("channel") or Channel.DEFAULT_VIEW_CHANNEL
    return Channel.objects.filter(name=name).first()


def get_request_channel_or_raise(request: HttpRequest) -> Channel:
    if channel := get_request_channel(request):
        return channel
    raise Http404


@dataclass(frozen=True)
class ChannelQueryParam:
    param: str
    is_default_channel: bool


def get_channel_query_parameter(channel: Channel) -> ChannelQueryParam:
    return ChannelQueryParam(
        param=f"?channel={channel.name}",
        is_default_channel=channel.name == Channel.DEFAULT_VIEW_CHANNEL,
    )


def get_database_in_channel(db_slug: str, channel: Channel) -> SpreadsheetDatabase | None:
    return SpreadsheetDatabase.objects.filter(slug=db_slug, channels=channel).first()


def get_database_in_channel_or_raise(db_slug: str, channel: Channel) -> SpreadsheetDatabase:
    if db := get_database_in_channel(db_slug, channel):
        return db
    raise Http404("No such database on this channel.")
        