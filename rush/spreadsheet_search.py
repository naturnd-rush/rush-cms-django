"""
Search for the public spreadsheet database pages: the search box on a database's page
and the search across every database on the index page.

Each word typed must appear somewhere in a row; case, accents and HTML are ignored,
small typos are tolerated, and synonyms (managed in the admin as "Search term
synonyms") count as matches too. Rows are ranked by where their words match: a match
in the row's title (its first primary column) outranks one further right, and within
a column an exact match beats a typo match, which beats a synonym.

Matches come back wrapped in <mark class="search-match"> so the pages can show why a
row was found.
"""

import html
import re
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field

from django.utils.html import json_script, strip_tags
from django.utils.safestring import mark_safe

from rush.models import SearchTermSynonyms, SpreadsheetDatabase
from rush.models.utils import (
    SummernoteTextCleaner,
    infer_spreadsheet_columns,
    linkify_urls,
    read_spreadsheet_rows,
)

WORD_CHAR = r"[^\W_]"  # a letter or digit, in any script
WORD_RE = re.compile(rf"{WORD_CHAR}+")
_COMBINING_MARKS_RE = re.compile("[̀-ͯ]")

# How a search term matches some text.
EXACT, TYPO, SYNONYM = 3, 2, 1


# ---- Text


def normalize(text: str) -> str:
    """Lower case, without accents: "Café" -> "cafe"."""
    return _COMBINING_MARKS_RE.sub("", unicodedata.normalize("NFD", text)).lower()


def plain_text(value) -> str:
    """A cell's text without its HTML."""
    if value is None:
        return ""
    if not isinstance(value, str):
        return str(value)
    return html.unescape(strip_tags(value))


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """
    Normalize text one character at a time, remembering which original character each
    normalized character came from (the map ends with len(text)).
    """
    norm, index_map = [], []
    for i, char in enumerate(text):
        n = normalize(char)
        norm.append(n)
        index_map.extend([i] * len(n))
    index_map.append(len(text))
    return "".join(norm), index_map


@dataclass(frozen=True)
class TextEntry:
    """Normalized text and its distinct words, precomputed for searching."""

    text: str
    words: tuple[str, ...]

    @classmethod
    def of(cls, text: str) -> "TextEntry":
        return cls(text, tuple(dict.fromkeys(WORD_RE.findall(text))))


@dataclass(frozen=True)
class RowEntry(TextEntry):
    """A row's searchable text: the whole row, and each column in ranking order."""

    cols: tuple[TextEntry, ...] = ()

    @classmethod
    def of_values(cls, values: list) -> "RowEntry":
        cols = tuple(TextEntry.of(normalize(plain_text(v))) for v in values)
        whole = TextEntry.of(" \n ".join(c.text for c in cols))
        return cls(whole.text, whole.words, cols)


# ---- Queries


def _phrase_pattern(phrase: str) -> str:
    """Regex for a (normalized) phrase, allowing any whitespace between its words."""
    return r"\s+".join(re.escape(word) for word in phrase.split(" "))


@dataclass(frozen=True)
class Term:
    """One search term, and patterns for the synonyms it also matches."""

    text: str
    synonyms: tuple[re.Pattern, ...] = ()


@dataclass(frozen=True)
class Synonyms:
    """Synonym groups, normalized like the row text."""

    groups: tuple[tuple[str, ...], ...]
    # Multi-word synonyms ("mental health"), longest first: kept together when found in a query.
    phrases: tuple[str, ...]

    @classmethod
    def of(cls, groups: list[list[str]]) -> "Synonyms":
        normalized = []
        for group in groups:
            terms = (" ".join(normalize(t).split()) for t in group)
            normalized.append(tuple(dict.fromkeys(t for t in terms if t)))
        phrases = {t for group in normalized for t in group if " " in t}
        return cls(tuple(normalized), tuple(sorted(phrases, key=len, reverse=True)))

    @classmethod
    def load(cls) -> "Synonyms":
        return cls.of([group.term_list for group in SearchTermSynonyms.objects.all()])


def _term_in_group(term: str, group: tuple[str, ...]) -> bool:
    """
    Does a typed term pick up this synonym group? Yes if it is one of the group's
    terms, the start of one (while typing, 4+ letters), or one of them plus a short
    ending ("finances" for "finance").
    """
    return any(
        t == term
        or (len(term) >= 4 and t.startswith(term))
        or (len(t) >= 4 and term.startswith(t) and len(term) - len(t) <= 3)
        for t in group
    )


def parse_query(query: str, synonyms: Synonyms) -> list[Term]:
    """Turn a query into search terms, each with the synonyms it also matches."""
    rest = normalize(query)
    texts = []
    for phrase in synonyms.phrases:
        pattern = re.compile(rf"(?<!{WORD_CHAR}){_phrase_pattern(phrase)}(?!{WORD_CHAR})")
        if pattern.search(rest):
            texts.append(phrase)
            rest = pattern.sub(" ", rest)
    texts.extend(WORD_RE.findall(rest))

    terms = []
    for text in texts:
        alternatives = dict.fromkeys(
            t for group in synonyms.groups if _term_in_group(text, group) for t in group if t != text
        )
        # Each synonym is matched from the start of a word, and may run on to the
        # word's end ("finance" finds "finances").
        patterns = tuple(re.compile(rf"(?<!{WORD_CHAR}){_phrase_pattern(t)}{WORD_CHAR}*") for t in alternatives)
        terms.append(Term(text, patterns))
    return terms


# ---- Matching


def allowed_typos(length: int) -> int:
    """Typos allowed for a word of this length: none for short words, which would match almost anything."""
    return 0 if length < 4 else 1 if length < 8 else 2


def edit_distance(a: str, b: str, limit: int) -> int:
    """Edit distance with adjacent swaps (Damerau), giving up (limit + 1) once it exceeds limit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2 = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i]
        row_min = i
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d = min(d, prev2[j - 2] + 1)
            cur.append(d)
            row_min = min(row_min, d)
        if row_min > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[len(b)]


def _typo_limit(term: Term) -> int:
    return 0 if " " in term.text else allowed_typos(len(term.text))


def _is_near_miss(term: str, word: str, limit: int) -> bool:
    """Is this word a near miss for the term, or for its start (so a typo is forgiven while typing)?"""
    return edit_distance(term, word, limit) <= limit or (
        len(word) > len(term) and edit_distance(term, word[: len(term)], limit) <= limit
    )


def term_match(term: Term, entry: TextEntry) -> int:
    """EXACT if the term appears as typed, TYPO for a typo match on a word, SYNONYM through a synonym, or 0."""
    if term.text in entry.text:
        return EXACT
    limit = _typo_limit(term)
    if limit and any(_is_near_miss(term.text, word, limit) for word in entry.words):
        return TYPO
    if any(pattern.search(entry.text) for pattern in term.synonyms):
        return SYNONYM
    return 0


def first_matched_column(entry: RowEntry, terms: list[Term]) -> int | None:
    """
    The earliest column (in ranking order) any term matches in: the column that ranks
    the row. None if the terms only match across cells or outside the row.
    """
    for i, col in enumerate(entry.cols):
        if any(term_match(term, col) for term in terms):
            return i
    return None


def score_row(entry: RowEntry, terms: list[Term], context: TextEntry | None = None) -> int:
    """
    Score a row: each term scores by the best column it matches in, so a match in the
    title always outranks one further right. 0 if any term doesn't match the row.
    A term that matches only `context` (e.g. the database's title) counts, at the lowest rank.
    """
    n = len(entry.cols)
    total = 0
    for term in terms:
        best = 0
        for i, col in enumerate(entry.cols):
            match = term_match(term, col)
            if match:
                best = (n - i) * EXACT + match
                break
        # Terms that only match across a cell boundary, or only the context, still
        # count, at the lowest rank.
        if not best and (term_match(term, entry) or (context and term_match(term, context))):
            best = 1
        if not best:
            return 0
        total += best
    return total


# ---- Highlighting


def match_ranges(norm: str, entry: RowEntry, terms: list[Term]) -> list[list[int]]:
    """
    Normalized [start, end) ranges in `norm` to highlight. Terms found in the row as
    typed are highlighted where they appear; terms that only matched through a typo
    highlight the nearby words instead. Synonyms are always highlighted, so it's clear
    why a row was found.
    """
    ranges = []
    for term in terms:
        text = term.text
        if text in entry.text:
            start = norm.find(text)
            while start != -1:
                ranges.append([start, start + len(text)])
                start = norm.find(text, start + 1)
        else:
            limit = _typo_limit(term)
            if limit:
                for m in WORD_RE.finditer(norm):
                    word = m.group()
                    if edit_distance(text, word, limit) <= limit:
                        ranges.append([m.start(), m.end()])
                    elif len(word) > len(text) and edit_distance(text, word[: len(text)], limit) <= limit:
                        ranges.append([m.start(), m.start() + len(text)])
        for pattern in term.synonyms:
            for m in pattern.finditer(norm):
                ranges.append([m.start(), m.end()])
    ranges.sort()
    merged = []
    for r in ranges:
        if merged and r[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], r[1])
        else:
            merged.append(r)
    return merged


def highlight_text(text: str, entry: RowEntry, terms: list[Term]) -> str:
    """Plain text as escaped HTML, with its matches wrapped in <mark>."""
    if not terms:
        return html.escape(text, quote=False)
    norm, index_map = normalize_with_map(text)
    out, pos = [], 0
    for start, end in match_ranges(norm, entry, terms):
        a, b = index_map[start], index_map[end - 1] + 1
        out.append(html.escape(text[pos:a], quote=False))
        out.append(f'<mark class="search-match">{html.escape(text[a:b], quote=False)}</mark>')
        pos = b
    out.append(html.escape(text[pos:], quote=False))
    return "".join(out)


_TAG_RE = re.compile(r"(<[^>]*>)")


def highlight_html(value, entry: RowEntry, terms: list[Term]):
    """A sanitized cell value with the matches in its text (not its tags) wrapped in <mark>."""
    if not terms:
        return value
    if not isinstance(value, str):
        text = str(value)
        marked = highlight_text(text, entry, terms)
        # Numbers stay numbers (for sorting) unless something in them matched.
        return value if marked == html.escape(text, quote=False) else marked
    parts = _TAG_RE.split(value)
    return "".join(part if i % 2 else highlight_text(html.unescape(part), entry, terms) for i, part in enumerate(parts))


def snippet(text: str, entry: RowEntry, terms: list[Term], before: int = 60, length: int = 160) -> str:
    """A highlighted excerpt of plain text around its first match."""
    norm, index_map = normalize_with_map(text)
    ranges = match_ranges(norm, entry, terms)
    first = index_map[ranges[0][0]] if ranges else 0
    start = max(0, first - before)
    end = min(len(text), start + length)
    excerpt = highlight_text(text[start:end], entry, terms)
    return ("…" if start else "") + excerpt + ("…" if end < len(text) else "")


# ---- Databases


def clean_cell(value):
    """
    Keep numbers as-is; sanitize strings so they are safe to render as HTML, then turn
    bare http(s):// URLs into links.
    """
    if isinstance(value, (int, float)):
        return value
    return linkify_urls(SummernoteTextCleaner.clean(str(value)))


@dataclass(frozen=True)
class DatabaseTable:
    """A database's rows, sanitized for the page, with each row's search entry."""

    # {"title", "field", "primary"} for each column, in file order.
    columns: list[dict]
    # Row dicts: "c0", "c1", ... (by file column) plus "_index", the row's position
    # in the file counting from 1 for the first row under the header.
    data: list[dict]
    entries: list[RowEntry]
    # Fields in ranking order: primary columns first, then the rest.
    ranked_fields: list[str]

    @classmethod
    def build(cls, db: SpreadsheetDatabase) -> "DatabaseTable":
        rows = read_spreadsheet_rows(db.file)
        primary = set(db.primary_columns)
        columns = [
            {"title": title, "field": f"c{i}", "primary": title in primary}
            for i, title in enumerate(infer_spreadsheet_columns(rows))
        ]
        ranked_fields = [c["field"] for c in columns if c["primary"]] + [
            c["field"] for c in columns if not c["primary"]
        ]
        data = []
        for index, row in enumerate(rows[1:], start=1):
            values = {f"c{i}": clean_cell(v) for i, v in enumerate(row)}
            values["_index"] = index
            data.append(values)
        entries = [RowEntry.of_values([row.get(f) for f in ranked_fields]) for row in data]
        return cls(columns, data, entries, ranked_fields)

    def column_title(self, field_name: str) -> str:
        return next(c["title"] for c in self.columns if c["field"] == field_name)

    def search(self, terms: list[Term], context: TextEntry | None = None) -> list["Hit"]:
        """
        Matching rows, best first (ties keep file order). Every row when there are no terms.
        Terms may also match `context` instead of the row (see score_row).
        """
        if not terms:
            return [Hit(row, entry, 0) for row, entry in zip(self.data, self.entries)]
        hits = []
        for row, entry in zip(self.data, self.entries):
            score = score_row(entry, terms, context)
            if score:
                hits.append(Hit(row, entry, score))
        hits.sort(key=lambda hit: -hit.score)
        return hits


@dataclass(frozen=True)
class Hit:
    row: dict
    entry: RowEntry
    score: int

    def highlighted_row(self, terms: list[Term]) -> dict:
        return {k: (v if k == "_index" else highlight_html(v, self.entry, terms)) for k, v in self.row.items()}


# Parsed tables, per process, so a search doesn't re-read every file. Keyed by what
# changes them: the file (a new upload gets a new name; the time catches a file
# replaced in place) and the primary columns (they set the ranking order).
_TABLE_CACHE: OrderedDict = OrderedDict()
_TABLE_CACHE_SIZE = 64
_TABLE_CACHE_LOCK = threading.Lock()


def load_table(db: SpreadsheetDatabase) -> DatabaseTable:
    try:
        modified = db.file.storage.get_modified_time(db.file.name)
    except (NotImplementedError, OSError):
        modified = None
    key = (db.pk, db.file.name, modified, tuple(db.primary_columns))
    with _TABLE_CACHE_LOCK:
        table = _TABLE_CACHE.get(key)
        if table is not None:
            _TABLE_CACHE.move_to_end(key)
            return table
    table = DatabaseTable.build(db)
    with _TABLE_CACHE_LOCK:
        _TABLE_CACHE[key] = table
        while len(_TABLE_CACHE) > _TABLE_CACHE_SIZE:
            _TABLE_CACHE.popitem(last=False)
    return table


@dataclass
class DatabaseResults:
    """One database's matches, for the search across every database."""

    db: SpreadsheetDatabase
    url: str
    count: int
    # The database's title, with what the search matched in it marked.
    title: str
    # Did the search match the database's title? Those databases are listed first.
    title_matched: bool
    # How many matching rows matched first in each column (ranking order), then how
    # many matched only across cells or through the title. Orders the databases.
    column_counts: list[int] = field(default_factory=list)
    # The best few, for the page without JavaScript: {"title": html, "column": str, "context": html}
    hits: list[dict] = field(default_factory=list)
    # The best few again, for the results table: {"columns": [...], "data": [highlighted rows]}
    table: dict = field(default_factory=dict)

    @property
    def table_script(self) -> str:
        """The results table's data, as a <script type="application/json"> element."""
        return json_script(self.table)


def search_databases(databases, query: str, url_for, shown: int = 5) -> list[DatabaseResults]:
    """
    Search every database. A database's title counts as part of each of its rows, so
    "housing" finds every row of a "Housing" database. `url_for(db)` gives the link
    for a database's results. Databases without a match are left out.

    Databases are ordered like the rows of one database: those whose title matched
    first, then by the most rows matching in their first column, then in their
    second column, and so on. Ties keep the order given.
    """
    terms = parse_query(query, Synonyms.load())
    if not terms:
        return []
    results = []
    for db in databases:
        table = load_table(db)
        title_entry = RowEntry.of_values([db.title])
        hits = table.search(terms, context=title_entry)
        if not hits:
            continue
        group = DatabaseResults(
            db=db,
            url=url_for(db),
            count=len(hits),
            title=mark_safe(highlight_text(db.title, title_entry, terms)),
            title_matched=any(term_match(term, title_entry) for term in terms),
            column_counts=_column_counts(hits, terms, len(table.ranked_fields)),
            table={"columns": table.columns, "data": [hit.highlighted_row(terms) for hit in hits[:shown]]},
        )
        title_field = table.ranked_fields[0] if table.ranked_fields else None
        for hit in hits[:shown]:
            title = plain_text(hit.row.get(title_field)) if title_field else ""
            item = {
                "title": mark_safe(highlight_text(title, hit.entry, terms)) if title else "Untitled entry",
                "column": "",
                "context": "",
            }
            # Terms the title doesn't explain: show the first other column one of them matched in.
            cols = hit.entry.cols
            unexplained = [term for term in terms if not (cols and term_match(term, cols[0]))]
            for i, col in enumerate(cols[1:], start=1):
                if any(term_match(term, col) for term in unexplained):
                    f = table.ranked_fields[i]
                    item["column"] = table.column_title(f)
                    item["context"] = mark_safe(snippet(plain_text(hit.row.get(f)), hit.entry, terms))
                    break
            group.hits.append(item)
        results.append(group)
    # Compare column counts position by position: pad the "matched elsewhere" count
    # past the widest database's columns, so it is always compared last.
    width = max((len(group.column_counts) for group in results), default=0)

    def rank(group: DatabaseResults):
        *columns, elsewhere = group.column_counts
        padded = columns + [0] * (width - 1 - len(columns)) + [elsewhere]
        return (group.title_matched, *padded)

    # sorted() is stable, so ties keep the given order.
    return sorted(results, key=rank, reverse=True)


def _column_counts(hits: list[Hit], terms: list[Term], columns: int) -> list[int]:
    """For DatabaseResults.column_counts: matches per first matched column, then the rest."""
    counts = [0] * (columns + 1)
    for hit in hits:
        i = first_matched_column(hit.entry, terms)
        counts[columns if i is None else i] += 1
    return counts
