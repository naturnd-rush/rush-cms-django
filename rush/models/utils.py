import csv
import datetime
import re
from io import BytesIO, StringIO
from urllib.parse import urlencode
from logging import getLogger

import bleach
import bleach.css_sanitizer
from bleach.callbacks import nofollow, target_blank
from bleach.linkifier import Linker
from bs4 import BeautifulSoup
from bs4.element import Tag as BSTag
from django.conf import settings
from django.core.files.base import ContentFile
from django.db.models.fields.files import FieldFile
from django.urls import reverse
from PIL import Image

from rush.middleware import DatabasesSubdomainMiddleware
from rush.models.validators import FiletypeValidator

logger = getLogger(__name__)


class CompressionFailed(Exception):
    """
    Compressing the image failed.
    """

    ...


def compress_image(image: FieldFile, pixel_width=128) -> ContentFile:
    """
    Compress and resize the given image and return it as a ContentFile.
    The returned ContentFile can be manually assigned to a model's FieldFile.
    """

    try:

        FiletypeValidator(
            valid_names=[
                "WEBP",
                "JPEG",
                "PNG",
                # NOTE: SVGs/TIFFs should not be compressed
            ]
        )(image)

        # Resize image
        img = Image.open(image)
        original_width, original_height = img.size
        pixel_width = min(original_width, pixel_width)
        w_ratio = pixel_width / original_width
        new_height = int(original_height * w_ratio)
        img = img.resize((pixel_width, new_height), Image.Resampling.LANCZOS)

        # Save to in-memory buffer
        img_io = BytesIO()
        img.save(
            img_io,
            format="WEBP",
            lossless=False,
            quality=90,  # 85-95 is visually lossless for most images
            method=6,  # 0-6, where 6 is the most compressed but takes longer
        )

        original_name = image.name
        compressed_name = (
            f"compressed_{original_name.split('/')[-1].rsplit('.', 1)[0]}.webp"
        )

        # Return a ContentFile with name
        return ContentFile(img_io.getvalue(), name=compressed_name)

    except Exception as e:
        logger.error(f"Failed to compress file: {image.name}.", exc_info=e)
        raise CompressionFailed from e


class SummernoteTextCleaner:
    """
    Responsible for sanitizing summernote TextField data before it
    gets saved to the database.
    """

    ALLOWED_TOOLTIP_TAGS = [
        "b",
        "i",
        "u",
        "p",
        "strong",
        "em",
        "a",
    ]

    ALLOWED_TAGS = [
        "p",
        "ul",
        "ol",
        "li",
        "strong",
        "em",
        "div",
        "span",
        "a",
        "blockquote",
        "pre",
        "figure",
        "figcaption",
        "br",
        "code",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "picture",
        "source",
        "img",
        "del",
        "b",
        "i",
        "u",
        "button",
        "input",
        "font",
    ]

    ALLOWED_ATTRIBUTES = [
        "alt",
        "class",
        "src",
        "srcset",
        "href",
        "media",
        "style",
        "align",
    ]

    # Which CSS properties are allowed in 'style' attributes (assuming style is
    # an allowed attribute)
    BLEACH_ALLOWED_STYLES = [
        "width",
        "height",
        "max-width",
        "max-height",
        "min-width",
        "min-height",
        "font-family",
        "font-weight",
        "font-size",
        "background-color",
        "color",
        "display",
        "padding",
        "padding-left",
        "padding-right",
        "padding-top",
        "padding-bottom",
        "margin",
        "margin-left",
        "margin-right",
        "margin-top",
        "margin-bottom",
    ]

    @classmethod
    def clean(cls, text: str, strict_clean=True) -> str:
        unescaped = text.replace("&quot;", "'")
        if strict_clean:
            cleaned = bleach.clean(
                text=unescaped,
                attributes=cls.ALLOWED_ATTRIBUTES,
                tags=cls.ALLOWED_TAGS,
                css_sanitizer=bleach.css_sanitizer.CSSSanitizer(
                    allowed_css_properties=cls.BLEACH_ALLOWED_STYLES,
                ),
            )
        else:
            cleaned = unescaped
        return cleaned

    @classmethod
    def clean_tooltip(cls, text: str, strict_clean=True) -> str:
        unescaped = text.replace("&quot;", "'")
        if strict_clean:
            cleaned = bleach.clean(text=unescaped, tags=cls.ALLOWED_TOOLTIP_TAGS)
        else:
            cleaned = unescaped
        return cleaned


# Excel date format codes and their strftime equivalents ("mm" after ":" is minutes).
_EXCEL_DATE_CODES = {"yyyy": "%Y", "yy": "%y", "mmmm": "%B", "mmm": "%b", "mm": "%m", "m": "%-m", ":mm": ":%M",
                     "dddd": "%A", "ddd": "%a", "dd": "%d", "d": "%-d", "hh": "%H", "h": "%-H", "ss": "%S", "am/pm": "%p"}
_EXCEL_DATE_CODE_RE = re.compile("|".join(sorted(map(re.escape, _EXCEL_DATE_CODES), key=len, reverse=True)), re.I)


def _xlsx_cell_value(cell):
    """A cell's value; dates as text in the cell's own Excel format (e.g. "mmm-yyyy" gives "Dec-2024")."""
    if cell.value is None:
        return ""
    if not isinstance(cell.value, (datetime.date, datetime.time)):
        return cell.value
    # Drop locale tags like [$-409], any extra format sections, and quotes/escapes around literal text.
    code = re.sub(r'\[[^\]]*\]|;.*|["\\]', "", cell.number_format)
    fmt = _EXCEL_DATE_CODE_RE.sub(lambda m: _EXCEL_DATE_CODES[m[0].lower()], code)
    if "%p" in fmt:
        fmt = fmt.replace("%-H", "%-I").replace("%H", "%I")
    return cell.value.strftime(fmt)


def databases_subdomain_url(name: str, kwargs: dict | None = None, channel: str | None = None) -> str:
    """
    Absolute URL of a page on the spreadsheet databases subdomain (config/urls_databases.py),
    with ?channel= added for any channel other than the default (published).
    """
    from rush.models.channel import Channel

    path = reverse(name, kwargs=kwargs, urlconf=DatabasesSubdomainMiddleware.URLCONF)
    query = f"?{urlencode({'channel': channel})}" if channel and channel != Channel.DEFAULT_VIEW_CHANNEL else ""
    return f"{settings.DATABASES_SUBDOMAIN_BASE_URL}{path}{query}"


def read_spreadsheet_rows(file: FieldFile) -> list[list]:
    """
    Read a CSV or XLSX file into a list of rows (the first row is the header).
    XLSX files are read from their first sheet; dates come back as text,
    formatted the way the spreadsheet shows them.
    """
    with file.open("rb") as f:
        raw = f.read()
    if file.name.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        sheet = load_workbook(BytesIO(raw), read_only=True, data_only=True).active
        return [[_xlsx_cell_value(cell) for cell in row] for row in sheet.iter_rows()]
    text = raw.decode("utf-8-sig", errors="replace")
    return list(csv.reader(StringIO(text)))


def infer_spreadsheet_columns(rows: list[list]) -> list[str]:
    """
    Column names from the header row. Blank headers become "Column N".
    """
    header = rows[0] if rows else []
    return [str(title).strip() or f"Column {i + 1}" for i, title in enumerate(header)]


# http:// and https:// URLs. Stops before whitespace, quotes, angle brackets (raw or
# escaped as &lt; / &gt;), and never ends on trailing punctuation such as "." or ")"
# from the surrounding sentence.
_URL_RE = re.compile(r"https?://(?:(?!&[lg]t;)[^\s<>\"'])*[^\s<>\"'.,;:!?)\]&]")
_url_linker = Linker(url_re=_URL_RE, parse_email=False, callbacks=[target_blank, nofollow])


def linkify_urls(html: str) -> str:
    """
    Turn bare http:// and https:// URLs in already-sanitized HTML into <a> links that open
    in a new tab. Existing links are kept (and also set to open in a new tab).
    """
    return _url_linker.linkify(html)
