import json
import logging
from collections import defaultdict
from typing import List
from urllib.parse import urljoin
from itertools import batched
import graphene
from bs4 import BeautifulSoup
from django.conf import settings
from django.db.models import Prefetch, QuerySet
from graphene.types import ResolveInfo
from graphene_django.types import DjangoObjectType
from django_ratelimit.core import is_ratelimited
from graphql import GraphQLError
import rapidfuzz

from rush import models
from rush.context_processors import base_url_from_request
from rush.models import Channel, MimeType
from rush.models.validators import (
    OGM_CAMPAIGN_RE,
    OGM_MAP_BROWSE_RE,
    OGM_MAP_EXPLORE_RE,
)
from rush.models.utils import infer_spreadsheet_columns, read_spreadsheet_rows
from rush.utils import get_client_ip, log_execution_time_with_result
from rush.views import render_spreadsheet_database_html

"""
The GraphQL Schema for RUSH models. For more information see: https://docs.graphene-python.org/projects/django/en/latest/.
"""


logger = logging.getLogger(__name__)


def convert_relative_links_to_absolute(html: str, base_media_url: str) -> str:
    """
    Convert all relative HTML <img> src and <a> href to absolute paths using HTTPS. External links should
    be preserved while unspecified domains should automatically resolve to the site's base-media-url.
    """
    base_media_domain = base_media_url.removeprefix("https://www.")
    soup = None
    try:
        soup = BeautifulSoup(html, "html.parser")

        def _convert(html_tag: str, key: str):
            for element in soup.find_all(html_tag):
                link = element.get(key)
                if not isinstance(link, str):
                    logger.error("Expected HTML link to be a string!", {"link": link})
                    continue

                if link.startswith("https://https://"):
                    link = link.replace("https://https://", "https://", 1)
                elif link.startswith("http://https://"):
                    link = link.replace("http://https://", "https://", 1)
                elif link.startswith("https://"):
                    # link is already formatted correctly
                    continue
                elif link.startswith("http://"):
                    link = link.replace("http://", "https://", 1)
                elif link.startswith("www."):
                    link = link.replace("www.", "https://www.", 1)
                elif link.startswith("//"):
                    link = link.replace("//", base_media_url, 1)
                elif link.startswith(base_media_domain):
                    # e.g., src = "admin.whatstherush.earth/example.png".
                    link = urljoin(
                        base_media_url,
                        link.replace(base_media_domain, "", 1).lstrip("/"),
                    )
                elif "." in link.split("/")[0]:
                    if MimeType.guess(link.split("/")[0]).guessed.is_valid:
                        # NOTE: This uses mime-type model to differentiate between a domain and a supported filetype.
                        # e.g., src = "example.png".
                        link = urljoin(base_media_url, link)
                    else:
                        # e.g., src = "google.com/example.png".
                        link = f"https://www.{link.lstrip(" / ")}"
                else:
                    # internal resource location with trailing slash
                    # e.g., src = "/example.png".
                    link = urljoin(base_media_url, link.lstrip("/"))

                element[key] = link

        tag_keys = {"img": "src", "a": "href"}
        for tag in tag_keys:
            key = tag_keys[tag]
            _convert(html_tag=tag, key=key)

        return str(soup)
    finally:
        if soup is not None:
            soup.decompose()


class ChannelType(DjangoObjectType):
    class Meta:
        model = models.Channel
        fields = [
            "id",
            "name",
            "description",
        ]


# Every root query takes this optional argument. Content tagged onto ANY of the named channels is
# served, so several channels can be unioned in one request. GraphQL coerces a bare string into a
# single-item list, so both `channels: "published"` and `channels: ["draft", "published"]` work.
CHANNELS_ARG = graphene.List(
    graphene.NonNull(graphene.String),
    required=False,
    description=(
        "The names of the channels to serve content from. Content tagged onto any one of them is "
        f"returned. Defaults to '{Channel.DEFAULT_VIEW_CHANNEL}'."
    ),
)


def scope_request_to_channels(
    info: ResolveInfo, channels: list[str] | None
) -> list[models.Channel]:
    """
    Resolve the channels a request is scoped to and stash them on the request context so that
    nested resolvers filter by the same channels as the root query they were reached through.
    """
    # dict.fromkeys de-duplicates the requested names without shuffling their order.
    channel_names = list(dict.fromkeys(channels or [Channel.DEFAULT_VIEW_CHANNEL]))
    resolved = models.Channel.objects.filter(name__in=channel_names)
    resolved_by_name = {channel.name: channel for channel in resolved}

    unknown = [name for name in channel_names if name not in resolved_by_name]
    if unknown:
        raise GraphQLError(
            "Unknown channel(s): {}.".format(", ".join(f"'{name}'" for name in unknown))
        )

    info.context.channels = [resolved_by_name[name] for name in channel_names]
    return info.context.channels


def request_channels(info: ResolveInfo) -> list[models.Channel]:
    """
    The channels the in-flight request was scoped to by its root query.
    """
    channels = getattr(info.context, "channels", None)
    if channels is None:
        # Reached through a root query that doesn't take a channels argument.
        channels = scope_request_to_channels(info, None)
    return channels


class MapDataType(DjangoObjectType):
    class Meta:
        model = models.MapData
        fields = [
            "id",
            "name",
            "provider_state",
            "geojson",
            "map_link",
            "campaign_link",
            "geotiff_link",
        ]

    geojson = graphene.String()
    ogm_map_id = graphene.String()
    ogm_campaign_id = graphene.String()
    map_link = graphene.String()
    campaign_link = graphene.String()
    geotiff_link = graphene.String()

    def resolve_map_link(self, info):
        if not isinstance(self, models.MapData):
            raise ValueError(
                "Expected object to be of type MapData when resolving query."
            )
        # LOG TODO: Log a warning here. This should be deprecated and I wanna make sure it's no longer being used when I delete it.
        return self.map_link

    def resolve_campaign_link(self, info):
        if not isinstance(self, models.MapData):
            raise ValueError(
                "Expected object to be of type MapData when resolving query."
            )
        # LOG TODO: Log a warning here. This should be deprecated and I wanna make sure it's no longer being used when I delete it.
        return self.campaign_link

    def resolve_geojson(self, info):
        if not isinstance(self, models.MapData):
            raise ValueError(
                "Expected object to be of type MapData when resolving query."
            )
        return self.geojson

    def resolve_geotiff_link(self, info):
        if not isinstance(self, models.MapData):
            return None
        if not self.geotiff.name:
            # .geotiff.name doesn't make an (ASYNC IN PROD) file-existance check, unlike .geotiff.
            return None
        return self.geotiff.url

    def resolve_ogm_map_id(self, info):
        if not isinstance(self, models.MapData) or not isinstance(self.map_link, str):
            return None
        for regex in [OGM_MAP_EXPLORE_RE, OGM_MAP_BROWSE_RE]:
            m = regex.match(self.map_link)
            if m:
                return m.group("id")
        # LOG TODO: Log error here...
        raise ValueError(f"{self.map_link} didn't match the expected map_link regex.")

    def resolve_ogm_campaign_id(self, info):
        if not isinstance(self, models.MapData) or not isinstance(
            self.campaign_link, str
        ):
            return None
        for regex in [OGM_CAMPAIGN_RE]:
            m = regex.match(self.campaign_link)
            if m:
                return m.group("id")
        # LOG TODO: Log error here...
        raise ValueError(
            f"{self.campaign_link} didn't match the expected campaign_link regex."
        )


class MapDataWithoutGeoJsonType(DjangoObjectType):
    class Meta:  # type: ignore
        model = models.MapData
        fields = [x for x in MapDataType._meta.fields if x != "geojson"]

    # Still need this resolved and field definition here because inheritance of
    # mapDataType in this class keeps geojson accessible for some reason...
    geotiff_link = graphene.String()

    def resolve_geotiff_link(self, info):
        if isinstance(self, models.MapData):
            if self.geotiff:
                return self.geotiff.url
            return None
        raise ValueError("Expected API object to be an instance of MapData!")

    ogm_map_id = graphene.String()
    ogm_campaign_id = graphene.String()

    def resolve_ogm_map_id(self, info):
        if not isinstance(self, models.MapData) or not isinstance(self.map_link, str):
            return None
        for regex in [OGM_MAP_EXPLORE_RE, OGM_MAP_BROWSE_RE]:
            m = regex.match(self.map_link)
            if m:
                return m.group("id")
        # LOG TODO: Log error here...
        raise ValueError(f"{self.map_link} didn't match the expected map_link regex.")

    def resolve_ogm_campaign_id(self, info):
        if not isinstance(self, models.MapData) or not isinstance(
            self.campaign_link, str
        ):
            return None
        for regex in [OGM_CAMPAIGN_RE]:
            m = regex.match(self.campaign_link)
            if m:
                return m.group("id")
        # LOG TODO: Log error here...
        raise ValueError(
            f"{self.campaign_link} didn't match the expected campaign_link regex."
        )


class StylesOnLayersType(DjangoObjectType):
    class Meta:
        model = models.StylesOnLayer
        fields = [
            "id",
            "legend_description",
            "display_order",
            "style",
            "layer",
            "min_zoom",
            "max_zoom",
        ]

    legend_description = graphene.String()

    def resolve_legend_description(self, info) -> str:
        if not isinstance(self, models.StylesOnLayer):
            raise ValueError(
                "Expected object to be of type StylesOnLayer when resolving query."
            )
        if not isinstance(self.legend_description, str):
            # Not sure why but the linter thinks self.content here is potentially
            # graphene.String() when the same code works for MapData.geojson.
            raise ValueError(
                "Expected StylesOnLayer.legend_description to be of type string at runtime."
            )

        base_media_url = base_url_from_request(info.context)
        return convert_relative_links_to_absolute(
            html=self.legend_description, base_media_url=base_media_url
        )


class StyleType(DjangoObjectType):
    class Meta:
        model = models.Style
        fields = [
            "id",
            "name",
            # stroke fields
            "draw_stroke",
            "stroke_color",
            "stroke_weight",
            "stroke_opacity",
            "stroke_line_cap",
            "stroke_line_join",
            "stroke_dash_array",
            "stroke_dash_offset",
            # fill fields
            "draw_fill",
            "fill_color",
            "fill_opacity",
            # marker fields
            "draw_marker",
            "marker_icon",
            "marker_icon_opacity",
            "marker_background_color",
            "marker_background_opacity",
            "marker_size",
            # circle fields
            "draw_circle",
            "circle_radius",
            "circle_stroke_color",
            "circle_stroke_weight",
            "circle_stroke_opacity",
            "circle_stroke_line_cap",
            "circle_stroke_line_join",
            "circle_stroke_dash_array",
            "circle_stroke_dash_offset",
            "circle_fill_color",
            "circle_fill_opacity",
        ]


class LayerType(DjangoObjectType):
    class Meta:
        model = models.Layer
        fields = [
            "id",
            "name",
            "legend_title",
            "map_data",
            "description",
            "styles_on_layer",
            "serialized_leaflet_json",
            "channels",
        ]

    styles_on_layer = graphene.List(StylesOnLayersType)

    def resolve_styles_on_layer(self, info):
        if isinstance(self, models.Layer):
            if prefetch_cache := getattr(self, "_prefetched_objects_cache", None):
                if "stylesonlayer_set" in prefetch_cache:
                    # use prefetched styles-on-layer if available
                    return self.stylesonlayer_set.all()  # type: ignore
            return models.StylesOnLayer.objects.filter(layer__id=self.id)
        raise ValueError("Expected Layer object while resolving query!")

    description = graphene.String()

    def resolve_description(self, info) -> str:
        if not isinstance(self, models.Layer):
            raise ValueError(
                "Expected object to be of type Layer when resolving query."
            )
        if not isinstance(self.description, str):
            # Not sure why but the linter thinks self.content here is potentially
            # graphene.String() when the same code works for MapData.geojson.
            raise ValueError(
                "Expected Layer.description to be of type string at runtime."
            )

        base_media_url = base_url_from_request(info.context)
        return convert_relative_links_to_absolute(
            html=self.description, base_media_url=base_media_url
        )

    serialized_leaflet_json = graphene.String()

    def resolve_serialized_leaflet_json(self, info) -> str:
        with log_execution_time_with_result(
            "resolve_serialized_leaflet_json", log_level=logging.DEBUG
        ) as result:
            if not isinstance(self, models.Layer):
                raise ValueError(
                    "Expected object to be of type Layer when resolving query."
                )
            if not isinstance(self.serialized_leaflet_json, dict):
                # Not sure why but the linter thinks self.serialized_leaflet_json here is potentially
                # graphene.String() when the same code works for MapData.geojson.
                raise ValueError(
                    "Expected Layer.serialized_leaflet_json to be of type dict at runtime."
                )

            result["layer_id"] = self.id
            result["layer_name"] = self.name

            data_obj = self.serialized_leaflet_json

            base_media_url = base_url_from_request(info.context)

            # Jeez, I can't wait until I move the serialization code to the backend...
            # HACK: This is for cleaning the image src to make sure it uses the absolute media url.
            for feature in data_obj["featureCollection"]["features"]:
                if "properties" in feature:
                    properties = feature["properties"]
                    if (
                        "__popupHTML" in properties
                        and properties["__popupHTML"] is not None
                    ):
                        properties["__popupHTML"] = convert_relative_links_to_absolute(
                            html=properties["__popupHTML"],
                            base_media_url=base_media_url,
                        )
                    if (
                        "__pointDivIconStyleProps" in properties
                        and "html" in properties["__pointDivIconStyleProps"]
                        and properties["__pointDivIconStyleProps"]["html"] is not None
                    ):
                        properties["__pointDivIconStyleProps"]["html"] = (
                            convert_relative_links_to_absolute(
                                html=properties["__pointDivIconStyleProps"]["html"],
                                base_media_url=base_media_url,
                            )
                        )
            return json.dumps(data_obj)


class LayerTypeWithoutSerializedLeafletJSON(DjangoObjectType):
    """
    Defensive type to prevent people from querying serializedLeafletJSON from allLayers, which
    would be too computationally expensive and probably isn't needed by any API client.
    """

    map_data = graphene.Field(MapDataWithoutGeoJsonType)

    class Meta:  # type: ignore
        model = models.Layer
        fields = [
            "id",
            "name",
            "description",
            "map_data",
        ]

    description = graphene.String()

    def resolve_description(self, info) -> str:
        if not isinstance(self, models.Layer):
            raise ValueError(
                "Expected object to be of type Layer when resolving query."
            )
        if not isinstance(self.description, str):
            # Not sure why but the linter thinks self.content here is potentially
            # graphene.String() when the same code works for MapData.geojson.
            raise ValueError(
                "Expected Layer.description to be of type string at runtime."
            )

        base_media_url = base_url_from_request(info.context)
        return convert_relative_links_to_absolute(
            html=self.description, base_media_url=base_media_url
        )


class LayerOnLayerGroupType(DjangoObjectType):

    class Meta:
        model = models.LayerOnLayerGroup
        fields = [
            "active_by_default",
            "display_order",
        ]

    layer_id = graphene.String()

    def resolve_layer_id(self, info):
        if isinstance(self, models.LayerOnLayerGroup):
            return str(self.layer.id)
        raise ValueError("Expected LayerOnLayerGroup object while resolving query!")


class LayerGroupOnQuestionType(DjangoObjectType):
    class Meta:
        model = models.LayerGroupOnQuestion
        fields = [
            "group_name",
            "group_description",
            "display_order",
        ]

    group_description = graphene.String()

    def resolve_group_description(self, info) -> str:
        if not isinstance(self, models.LayerGroupOnQuestion):
            raise ValueError(
                "Expected object to be of type LayerGroupOnQuestion when resolving query."
            )
        if not isinstance(self.group_description, str):
            # Not sure why but the linter thinks self.group_description here is potentially
            # graphene.String() when the same code works for MapData.geojson.
            raise ValueError(
                "Expected page.group_description to be of type string at runtime."
            )

        base_media_url = base_url_from_request(info.context)
        return convert_relative_links_to_absolute(
            html=self.group_description, base_media_url=base_media_url
        )

    layers_on_layer_group = graphene.List(LayerOnLayerGroupType)

    def resolve_layers_on_layer_group(self, info):
        if isinstance(self, models.LayerGroupOnQuestion):
            if prefetch_cache := getattr(self, "_prefetched_objects_cache", None):
                if "layers" in prefetch_cache:
                    # use prefetched layers if available
                    return self.layers.all().filter(layer__channels__in=request_channels(info)).distinct()  # type: ignore
            return (
                models.LayerOnLayerGroup.objects.filter(layer_group_on_question=self)
                .distinct()
                .select_related("layer")
                .defer(
                    "layer__serialized_leaflet_json",
                )
                .filter(layer__channels__in=request_channels(info))
            )
        raise ValueError("Expected LayerGroupOnQuestion object while resolving query!")


class QuestionTabType(DjangoObjectType):

    class Meta:
        model = models.QuestionTab
        fields = [
            "id",
            "title",
            "content",
            "display_order",
            "slug",
            "icon_url",
            "zoom",
            "center_lat",
            "center_long",
            "layer_ids",
        ]

    icon_url = graphene.String()
    center_lat = graphene.Float()
    center_long = graphene.Float()
    layer_ids = graphene.List(graphene.String)

    def resolve_center_lat(self, info):
        if isinstance(self, models.QuestionTab):
            return float(self.center_lat) if self.center_lat is not None else None
        raise ValueError("Expected QuestionTab object while resolving query!")

    def resolve_center_long(self, info):
        if isinstance(self, models.QuestionTab):
            return float(self.center_long) if self.center_long is not None else None
        raise ValueError("Expected QuestionTab object while resolving query!")

    def resolve_layer_ids(self, info):
        """
        Ids of the layers to toggle on when this tab is selected, limited to the request's channels.
        """
        if isinstance(self, models.QuestionTab):
            return [
                str(layer_id)
                for layer_id in self.layers.filter(  # type: ignore
                    channels__in=request_channels(info)
                )
                .distinct()
                .values_list("id", flat=True)
            ]
        raise ValueError("Expected QuestionTab object while resolving query!")

    def resolve_icon_url(self, info):
        if isinstance(self, models.QuestionTab):
            url = str(self.icon.file.url)
            if url.startswith(settings.MEDIA_URL):
                # HACK: For some reason that I cannot figure out, the media
                # url gets appended to the start of this file field, but not
                # any others that I have observed. This is a hacky fix.
                return url.removeprefix(settings.MEDIA_URL)
            return url
        raise ValueError("Expected QuestionTab object while resolving query!")

    content = graphene.String()

    def resolve_content(self, info) -> str:
        if not isinstance(self, models.QuestionTab):
            raise ValueError(
                "Expected object to be of type QuestionTab when resolving query."
            )
        if not isinstance(self.content, str):
            # Not sure why but the linter thinks self.content here is potentially
            # graphene.String() when the same code works for MapData.geojson.
            raise ValueError(
                "Expected QuestionTab.content to be of type string at runtime."
            )

        base_media_url = base_url_from_request(info.context)
        return convert_relative_links_to_absolute(
            html=self.content, base_media_url=base_media_url
        )


class InitiativeTagType(DjangoObjectType):
    class Meta:
        model = models.InitiativeTag
        fields = ["id", "name", "text_color", "background_color"]


class InitiativeType(DjangoObjectType):
    class Meta:
        model = models.Initiative
        fields = [
            "id",
            "title",
            "link",
            "image",
            "content",
            "tags",
            "channels",
        ]

    content = graphene.String()

    def resolve_content(self, info) -> str:
        if not isinstance(self, models.Initiative):
            raise ValueError(
                "Expected object to be of type Initiative when resolving query."
            )
        if not isinstance(self.content, str):
            # Not sure why but the linter thinks self.content here is potentially
            # graphene.String() when the same code works for MapData.geojson.
            raise ValueError(
                "Expected initiative.content to be of type string at runtime."
            )

        base_media_url = base_url_from_request(info.context)
        return convert_relative_links_to_absolute(
            html=self.content, base_media_url=base_media_url
        )


class QuestionSashType(DjangoObjectType):
    class Meta:
        model = models.QuestionSash
        fields = [
            "id",
            "text",
            "text_color",
            "background_color",
        ]


class BasemapSourceType(DjangoObjectType):
    class Meta:
        model = models.BasemapSource
        fields = [
            "name",
            "tile_url",
            "max_zoom",
            "attribution",
            # "is_default"
            # ^^ excluded because being "default" is an overloaded concept here. When you see "is_default=True", it means that
            #    that basemap is the global default basemap for all questions at question-editing time, while "is_default_for_question"
            #    means that when a particular question is clicked on by a visitor to the site, that is the basemap that should be loaded
            #    by default.
        ]


class BasemapSourceOnQuestionType(DjangoObjectType):
    class Meta:
        model = models.BasemapSourceOnQuestion
        fields = [
            "basemap_source",
            "is_default_for_question",
        ]


class QuestionType(DjangoObjectType):
    class Meta:
        model = models.Question
        fields = [
            "id",
            "title",
            "subtitle",
            "image",
            "sash",
            "initiatives",
            "tabs",
            "slug",
            "display_order",
            "basemaps",
            "num_initiatives",
            "channels",
        ]

    # Link one half of the many-to-many through table in the graphql schema
    layer_groups_on_question = graphene.List(LayerGroupOnQuestionType)

    def resolve_layer_groups_on_question(self, info):
        if prefetch_cache := getattr(self, "_prefetched_objects_cache", None):
            if "layer_groups" in prefetch_cache:
                # use prefetched layer-groups if available
                return self.layer_groups.all()  # type: ignore
        return models.LayerGroupOnQuestion.objects.filter(question=self)

    basemaps = graphene.List(BasemapSourceOnQuestionType)

    def resolve_basemaps(self, info):
        return models.BasemapSourceOnQuestion.objects.filter(question=self)

    def resolve_initiatives(self, info):
        return models.Initiative.objects.filter(
            channels__in=request_channels(info), question=self
        ).distinct()

    num_initiatives = graphene.Int()

    def resolve_num_initiatives(self, info):
        return (
            models.Initiative.objects.filter(
                channels__in=request_channels(info), question=self
            )
            .distinct()
            .count()
        )


class LayerSearchResultTextMatchSnippetType(graphene.ObjectType):
    """
    A snippet of text that has a high match score against the query.
    """

    snippet = graphene.String()
    score = graphene.Float()


class LayerSearchResultQuestionTabTextMatchSnippet(graphene.ObjectType):
    """
    A snippet of text related to a specific question tab that has a high match score against the query.
    """

    question = graphene.Field(QuestionType)
    question_tab = graphene.Field(QuestionTabType)
    snippet = graphene.Field(LayerSearchResultTextMatchSnippetType)


class LayerSearchResultType(graphene.ObjectType):
    """
    A layer matched by a fuzzy search on its name, along with how well it matched.
    """

    layer = graphene.Field(LayerTypeWithoutSerializedLeafletJSON)
    layer_title_score = graphene.Float(
        description="The rapidfuzz match score, from 0 to 100."
    )
    legend_description_snippets = graphene.List(LayerSearchResultTextMatchSnippetType)
    question_tab_snippets = graphene.List(LayerSearchResultQuestionTabTextMatchSnippet)


class SpreadsheetDatabaseFields:
    """Fields shared by the list and detail spreadsheet database types."""

    interpreted_columns = graphene.List(graphene.NonNull(graphene.String), required=True)
    primary_columns = graphene.List(graphene.NonNull(graphene.String), required=True)
    url = graphene.String(description="Absolute URL of the public database page.")
    file_url = graphene.String(description="Absolute URL of the uploaded CSV/XLSX file.")

    def resolve_url(self, info):
        return info.context.build_absolute_uri(self.get_absolute_url())

    def resolve_file_url(self, info):
        return info.context.build_absolute_uri(self.file.url) if self.file else None


# last_updated_by is left out on purpose: it's an admin user account.
SPREADSHEET_DATABASE_FIELDS = ["id", "title", "slug", "description", "last_updated_at", "created_at"]


class SpreadsheetDatabaseType(SpreadsheetDatabaseFields, DjangoObjectType):
    class Meta:
        model = models.SpreadsheetDatabase
        fields = SPREADSHEET_DATABASE_FIELDS

    html = graphene.String(
        description="The full HTML page (same as `url` serves). Reads the file, so only request it when needed."
    )

    def resolve_html(self, info):
        return render_spreadsheet_database_html(info.context, self)


class SpreadsheetDatabaseSummaryType(SpreadsheetDatabaseFields, DjangoObjectType):
    """A spreadsheet database without its page HTML, for listing."""

    class Meta:
        model = models.SpreadsheetDatabase
        fields = SPREADSHEET_DATABASE_FIELDS
        skip_registry = True


class PageType(DjangoObjectType):
    class Meta:
        model = models.Page
        fields = [
            "id",
            "title",
            "content",
            "background_image",
        ]

    content = graphene.String()

    def resolve_content(self, info) -> str:
        if not isinstance(self, models.Page):
            raise ValueError("Expected object to be of type Page when resolving query.")
        if not isinstance(self.content, str):
            # Not sure why but the linter thinks self.content here is potentially
            # graphene.String() when the same code works for MapData.geojson.
            raise ValueError("Expected page.content to be of type string at runtime.")

        base_media_url = base_url_from_request(info.context)
        return convert_relative_links_to_absolute(
            html=self.content, base_media_url=base_media_url
        )


def get_requested_fields(info: ResolveInfo) -> List[str]:
    """
    Get the graphene fields being resolved at this stage of the request.
    NOTE: Fields are returned in Graphql-style camelCase, e.g., "fieldName".
    """
    selection_set = info.field_nodes[0].selection_set
    if selection_set is None:
        return []
    requested_fields = []
    for field in selection_set.selections:
        name = getattr(field, "name", None)
        value = getattr(name, "value", None)
        if value is not None:
            requested_fields.append(value)
    return requested_fields


def optimized_map_data_resolve_qs(info: ResolveInfo) -> QuerySet[models.MapData]:
    """
    Defer expensive map-data fields when they're not requested to speed up loading times.
    """
    queryset = models.MapData.objects.all()
    requested_fields = get_requested_fields(info)
    if "geojson" not in requested_fields:
        queryset = queryset.defer("_geojson")
    return queryset.all()


def optimized_layer_resolve_qs(info: ResolveInfo) -> QuerySet[models.Layer]:
    """
    Defer expensive map-data fields when they're not requested to speed up loading times.
    """
    queryset = models.Layer.objects.all()
    requested_fields = get_requested_fields(info)
    if "serializedLeafletJson" not in requested_fields:
        # We know we won't be accessing serialized_leaflet_json
        queryset = queryset.defer("serialized_leaflet_json")
    # This will always send another request when accessing _geojson, but
    # it will speed up queries that don't access _geojson significantly.
    queryset = queryset.select_related("map_data").defer("map_data___geojson")

    # Styles on a layer are often fetched at the same time.
    queryset = queryset.prefetch_related("stylesonlayer_set")

    return queryset.all()


def optimized_question_resolve_qs() -> QuerySet[models.Question]:
    """
    Defer the expensive `serialized_leaflet_json` field and prefetch layers + layer-groups.
    """
    return models.Question.objects.prefetch_related(
        Prefetch(
            # Prefetch layer groups on each question
            "layer_groups",
            queryset=models.LayerGroupOnQuestion.objects.prefetch_related(
                Prefetch(
                    # Prefetch layer ids on each layer group
                    "layers",
                    queryset=models.LayerOnLayerGroup.objects.select_related("layer")
                    .defer("layer__serialized_leaflet_json")
                    .order_by("display_order"),
                )
            ).order_by("display_order"),
        ),
    ).prefetch_related("basemaps")


class Query(graphene.ObjectType):

    base_admin_url = graphene.Field(graphene.String)

    layer = graphene.Field(
        LayerType, id=graphene.UUID(required=True), channels=CHANNELS_ARG
    )

    search_layers = graphene.List(
        LayerSearchResultType,
        query=graphene.String(required=True),
        limit=graphene.Int(default_value=10),
        channels=CHANNELS_ARG,
    )

    questions_by_layer = graphene.List(
        QuestionType,
        layer_id=graphene.UUID(required=True),
        channels=CHANNELS_ARG,
        description="The questions that have the given layer in one of their layer groups.",
    )

    all_questions = graphene.List(QuestionType, channels=CHANNELS_ARG)
    question = graphene.Field(
        QuestionType, id=graphene.UUID(required=True), channels=CHANNELS_ARG
    )
    question_by_slug = graphene.Field(
        QuestionType, slug=graphene.String(required=True), channels=CHANNELS_ARG
    )
    question_tab_by_id = graphene.Field(
        QuestionTabType, id=graphene.UUID(required=True), channels=CHANNELS_ARG
    )
    question_tab_by_slug = graphene.Field(
        QuestionTabType,
        question_slug=graphene.String(required=True),
        question_tab_slug=graphene.String(required=True),
        channels=CHANNELS_ARG,
    )
    default_question_tab = graphene.Field(
        QuestionTabType,
        question_slug=graphene.String(required=True),
        channels=CHANNELS_ARG,
    )

    all_map_datas = graphene.List(MapDataWithoutGeoJsonType)
    map_data = graphene.Field(MapDataType, id=graphene.UUID(required=True))
    map_data_by_dropdown_name = graphene.Field(
        MapDataType, dropdownName=graphene.String(required=True)
    )

    all_styles_on_layers = graphene.List(StylesOnLayersType)
    styles_on_layer = graphene.Field(
        StylesOnLayersType, id=graphene.UUID(required=True)
    )

    all_styles = graphene.List(StyleType)
    style = graphene.Field(StyleType, id=graphene.UUID(required=True))

    all_pages = graphene.List(PageType)
    page = graphene.Field(PageType, id=graphene.UUID(required=True))

    all_spreadsheet_databases = graphene.List(
        graphene.NonNull(SpreadsheetDatabaseSummaryType),
        required=True,
        channels=CHANNELS_ARG,
        description="Every spreadsheet database on the requested channels, sorted by title (without page HTML).",
    )
    spreadsheet_database = graphene.Field(
        SpreadsheetDatabaseType, slug=graphene.String(required=True), channels=CHANNELS_ARG
    )

    def resolve_base_admin_url(self, info):
        return base_url_from_request(info.context)

    def resolve_layer(self, info, id, channels: list[str] | None = None):
        return (
            optimized_layer_resolve_qs(info)
            .filter(channels__in=scope_request_to_channels(info, channels))
            .distinct()
            .get(pk=id)
        )

    def resolve_search_layers(
        self, info, query: str, limit: int, channels: list[str] | None = None
    ):
        SNIPPET_WORD_CHUNK_SIZE = 8
        MAX_LEGEND_DESCRIPTION_SNIPPETS = 5
        MAX_SNIPPETS_PER_QUESTION_TAB = 5

        # The way rapid fuzz works makes the really common search term "and," overpower other, more
        # important, contextual words. This is just a little hack to prevent that.
        query = query.replace(" and ", "")

        def match_snippets(
            html: str, max_snippets: int
        ) -> list[LayerSearchResultTextMatchSnippetType]:
            """
            Split the (HTML) text into word chunks and return the chunks that contain the query,
            best matching first. Containment ignores case and punctuation.
            """
            words = BeautifulSoup(html, "html.parser").get_text(" ").split()
            chunks = [
                " ".join(chunk) for chunk in batched(words, SNIPPET_WORD_CHUNK_SIZE)
            ]
            matches = [
                LayerSearchResultTextMatchSnippetType(
                    snippet=chunk,
                    score=rapidfuzz.fuzz.WRatio(processed_query, processed_chunk),
                )
                for chunk in chunks
                if processed_query
                and processed_query
                in (processed_chunk := rapidfuzz.utils.default_process(chunk))
            ]
            matches.sort(key=lambda match: match.score, reverse=True)
            return matches[:max_snippets]

        processed_query = rapidfuzz.utils.default_process(query)

        scoped_channels = scope_request_to_channels(info, channels)
        layers = list(
            models.Layer.objects.filter(channels__in=scoped_channels)
            .distinct()
            .select_related("map_data")
            .defer("serialized_leaflet_json", "map_data___geojson")
        )

        # Find which (channel-visible) questions each layer is on. DISTINCT here only covers two ids,
        # instead of every QuestionTab + Question column (including the large tab content).
        visible_question_ids = models.Question.objects.filter(
            channels__in=scoped_channels
        ).values("id")
        question_ids_by_layer_id = defaultdict(set)
        for layer_id, question_id in (
            models.LayerOnLayerGroup.objects.filter(
                layer_id__in=[layer.id for layer in layers],
                layer_group_on_question__question_id__in=visible_question_ids,
            )
            .values_list("layer_id", "layer_group_on_question__question_id")
            .distinct()
        ):
            question_ids_by_layer_id[layer_id].add(question_id)

        # Fetch the question tabs for all those questions in a single query.
        question_tabs_by_question_id = defaultdict(list)
        for question_tab in models.QuestionTab.objects.filter(
            question_id__in=set().union(*question_ids_by_layer_id.values())
        ).select_related("question"):
            question_tabs_by_question_id[question_tab.question_id].append(question_tab)

        results = []
        for layer in layers:
            title_score = rapidfuzz.fuzz.WRatio(
                query,
                layer.name,
                processor=rapidfuzz.utils.default_process,
            )
            question_tab_snippets = [
                LayerSearchResultQuestionTabTextMatchSnippet(
                    question=question_tab.question,
                    question_tab=question_tab,
                    snippet=snippet,
                )
                for question_id in question_ids_by_layer_id[layer.id]
                for question_tab in question_tabs_by_question_id[question_id]
                for snippet in match_snippets(
                    question_tab.content, MAX_SNIPPETS_PER_QUESTION_TAB
                )
            ]
            results.append(
                LayerSearchResultType(
                    layer=layer,
                    layer_title_score=title_score,
                    legend_description_snippets=match_snippets(
                        layer.description, MAX_LEGEND_DESCRIPTION_SNIPPETS
                    ),
                    question_tab_snippets=question_tab_snippets,
                )
            )
        results.sort(key=lambda result: result.layer_title_score, reverse=True)
        return results[:limit]

    def resolve_layer_group(self, info, question_id):
        return (
            models.LayerGroupOnQuestion.objects.filter(
                layeronquestion__question__id=question_id
            )
            .select_related("layer_on_layer_group")
            .distinct()
        )

    def resolve_all_questions(self, info, channels: list[str] | None = None):
        return (
            optimized_question_resolve_qs()
            .filter(channels__in=scope_request_to_channels(info, channels))
            .distinct()
        )

    def resolve_questions_by_layer(
        self, info, layer_id, channels: list[str] | None = None
    ):
        return (
            optimized_question_resolve_qs()
            .filter(
                channels__in=scope_request_to_channels(info, channels),
                layer_groups__layers__layer__id=layer_id,
            )
            .distinct()
        )

    def resolve_question(self, info, id, channels: list[str] | None = None):
        return (
            optimized_question_resolve_qs()
            .filter(channels__in=scope_request_to_channels(info, channels))
            .distinct()
            .get(pk=id)
        )

    def resolve_question_by_slug(
        self, info, slug: str, channels: list[str] | None = None
    ):
        return (
            models.Question.objects.filter(
                channels__in=scope_request_to_channels(info, channels)
            )
            .distinct()
            .get(slug=slug)
        )

    def resolve_question_tab_by_slug(
        self,
        info,
        question_slug: str,
        question_tab_slug: str,
        channels: list[str] | None = None,
    ):
        return (
            models.QuestionTab.objects.filter(
                slug=question_tab_slug,
                question__slug=question_slug,
                question__channels__in=scope_request_to_channels(info, channels),
            )
            .distinct()
            .first()
        )

    def resolve_default_question_tab(
        self, info, question_slug: str, channels: list[str] | None = None
    ):
        return (
            models.QuestionTab.objects.filter(
                question__slug=question_slug,
                question__channels__in=scope_request_to_channels(info, channels),
            )
            .distinct()
            .first()
        )

    def resolve_question_tab_by_id(self, info, id, channels: list[str] | None = None):
        return (
            models.QuestionTab.objects.filter(
                question__channels__in=scope_request_to_channels(info, channels),
            )
            .distinct()
            .get(pk=id)
        )

    def resolve_all_map_datas(self, info):
        return optimized_map_data_resolve_qs(info).all()

    def resolve_map_data(self, info, id):
        return optimized_map_data_resolve_qs(info).get(pk=id)

    def resolve_map_data_by_dropdown_name(self, info, dropdownName: str):
        optimized_map_data_resolve_qs(info).get(name=dropdownName.split("(")[0].strip())

    def resolve_all_styles_on_layers(self, info):
        return models.StylesOnLayer.objects.all()

    def resolve_styles_on_layer(self, info, id):
        return models.StylesOnLayer.objects.get(pk=id)

    def resolve_all_styles(self, info):
        return models.Style.objects.all()

    def resolve_style(self, info, id):
        return models.Style.objects.get(pk=id)

    def resolve_all_pages(self, info):
        return models.Page.objects.all()

    def resolve_page(self, info, id):
        return models.Page.objects.get(pk=id)

    def resolve_all_spreadsheet_databases(self, info, channels: list[str] | None = None):
        return list(
            models.SpreadsheetDatabase.objects.filter(channels__in=scope_request_to_channels(info, channels))
            .distinct()
            .order_by("title")
        )

    def resolve_spreadsheet_database(self, info, slug: str, channels: list[str] | None = None):
        return (
            models.SpreadsheetDatabase.objects.filter(channels__in=scope_request_to_channels(info, channels))
            .filter(slug=slug)
            .first()
        )


class ReportSpreadsheetDatabaseProblem(graphene.Mutation):
    """
    Report that a row of a spreadsheet database looks wrong. Public: anyone
    viewing a database page can send one, so it is rate limited per IP address.
    """

    class Arguments:
        slug = graphene.String(required=True, description="The spreadsheet database's slug.")
        row_index = graphene.Int(
            required=True, description="Position of the row in the file, counting from 1 for the first row under the header."
        )
        description = graphene.String(required=True, description="What looks wrong.")
        contact = graphene.String(description="Optional email or other contact details.")
        consent_text = graphene.String(description="The consent wording shown next to the contact field.")
        page_url = graphene.String(description="The page the report was sent from.")
        website = graphene.String(description="Leave empty. A hidden field that only bots fill in.")

    ok = graphene.Boolean(required=True)
    errors = graphene.List(graphene.NonNull(graphene.String), required=True)

    RATE = "5/h"

    @classmethod
    def mutate(
        cls, root, info, slug, row_index, description, contact="", consent_text="", page_url="", website=""
    ):
        Report = models.SpreadsheetDatabaseProblemReport
        request = info.context
        # Bots fill in the hidden field: pretend it worked, but keep nothing.
        if website:
            return cls(ok=True, errors=[])
        if is_ratelimited(request, group="spreadsheet-problem-report", key=get_client_ip, rate=cls.RATE, increment=True):
            return cls(ok=False, errors=["Too many reports from your connection. Please try again later."])

        description = (description or "").strip()
        contact = (contact or "").strip()
        errors = []
        if not description:
            errors.append("Please describe what looks wrong.")
        elif len(description) > Report.DESCRIPTION_MAX_LENGTH:
            errors.append(f"Please keep the description under {Report.DESCRIPTION_MAX_LENGTH} characters.")
        if len(contact) > Report.CONTACT_MAX_LENGTH:
            errors.append(f"Please keep the contact details under {Report.CONTACT_MAX_LENGTH} characters.")
        db = models.SpreadsheetDatabase.objects.filter(slug=slug).first()
        if db is None:
            errors.append("That database doesn't exist.")
        if errors:
            return cls(ok=False, errors=errors)

        # Copy the row from the file on the server, so the snapshot can't be faked.
        rows = read_spreadsheet_rows(db.file)
        body = rows[1:]
        if not 1 <= row_index <= len(body):
            return cls(ok=False, errors=["That row doesn't exist. The database may have changed: reload the page."])
        # [column, value] pairs: a JSON object would lose the column order in the database.
        snapshot = [[title, str(value)] for title, value in zip(infer_spreadsheet_columns(rows), body[row_index - 1])]

        Report.objects.create(
            database=db,
            row_index=row_index,
            row_snapshot=snapshot,
            file_name=db.file.name.rsplit("/", 1)[-1],
            description=description,
            contact=contact,
            consent_text=(consent_text or "").strip()[:1000] if contact else "",
            page_url=(page_url or "")[:2000] if (page_url or "").startswith(("http://", "https://")) else "",
        )
        return cls(ok=True, errors=[])


class Mutation(graphene.ObjectType):
    report_spreadsheet_database_problem = ReportSpreadsheetDatabaseProblem.Field()


def get_schema() -> graphene.Schema:
    return graphene.Schema(query=Query, mutation=Mutation)
