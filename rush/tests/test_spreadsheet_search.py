from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from pytest import fixture, mark

from rush.models import Channel, SearchTermSynonyms, SpreadsheetDatabase
from rush.spreadsheet_search import (
    EXACT,
    SYNONYM,
    TYPO,
    RowEntry,
    Synonyms,
    TextEntry,
    edit_distance,
    highlight_html,
    normalize,
    parse_query,
    score_row,
    term_match,
)

NO_SYNONYMS = Synonyms.of([])


def _terms(query, synonyms=NO_SYNONYMS):
    return parse_query(query, synonyms)


def test_normalize_ignores_case_and_accents():
    assert normalize("Café ÉCOLE") == "cafe ecole"


def test_edit_distance_counts_adjacent_swaps_as_one():
    assert edit_distance("youth", "yuoth", 2) == 1
    assert edit_distance("youth", "zzzzz", 1) == 2  # gave up past the limit


def test_term_match_exact_typo_and_synonym():
    synonyms = Synonyms.of([["money", "funding"]])
    entry = TextEntry.of("youth funding program")
    assert term_match(_terms("program")[0], entry) == EXACT
    assert term_match(_terms("progarm")[0], entry) == TYPO
    assert term_match(_terms("money", synonyms)[0], entry) == SYNONYM
    assert term_match(_terms("art")[0], entry) == 0


def test_short_words_allow_no_typos():
    assert term_match(_terms("art")[0], TextEntry.of("ark")) == 0


def test_multi_word_synonyms_stay_together():
    synonyms = Synonyms.of([["mental health", "wellbeing"]])
    terms = _terms("Mental  Health youth", synonyms)
    assert [t.text for t in terms] == ["mental health", "youth"]
    assert term_match(terms[0], TextEntry.of("a wellbeing program")) == SYNONYM


def test_every_term_must_match_and_title_matches_rank_first():
    title_match = RowEntry.of_values(["Youth Art", "A program"])
    description_match = RowEntry.of_values(["Program", "For youth"])
    terms = _terms("youth")
    assert score_row(title_match, terms) > score_row(description_match, terms) > 0
    assert score_row(title_match, _terms("youth sports")) == 0


def test_highlight_html_marks_text_but_not_tags():
    value = '<a href="https://youth.example">Youth &amp; art</a>'
    entry = RowEntry.of_values([value])
    assert highlight_html(value, entry, _terms("youth")) == (
        '<a href="https://youth.example"><mark class="search-match">Youth</mark> &amp; art</a>'
    )


def test_highlight_html_keeps_unmatched_numbers():
    entry = RowEntry.of_values([42, "youth"])
    assert highlight_html(42, entry, _terms("youth")) == 42


# ---- Views


@fixture
def databases(tmp_path):
    with override_settings(MEDIA_ROOT=str(tmp_path)):
        published = Channel.objects.published()

        def create(slug, title, csv):
            db = SpreadsheetDatabase.objects.create(
                title=title, slug=slug, file=SimpleUploadedFile(f"{slug}.csv", csv.encode())
            )
            db.channels.set([published])
            return db

        yield [
            create("youth", "Youth programs", "Name,Description\nArt club,Painting for youth\nSoccer,Sports\n"),
            create("seniors", "Senior programs", "Name,Description\nChess,Games\n"),
        ]


def _client():
    return Client(HTTP_HOST="databases.localhost")


@mark.django_db
def test_database_search_returns_matching_rows_marked(databases):
    response = _client().get("/youth/search", {"q": "paintng"})
    body = response.json()
    assert body["total"] == 2
    assert [row["_index"] for row in body["rows"]] == [1]
    assert '<mark class="search-match">Painting</mark>' in body["rows"][0]["c1"]


@mark.django_db
def test_database_search_without_query_returns_every_row(databases):
    body = _client().get("/youth/search").json()
    assert [row["_index"] for row in body["rows"]] == [1, 2]


@mark.django_db
def test_database_page_starts_with_the_search_in_q(databases):
    response = _client().get("/youth", {"q": "soccer"})
    table = response.context["table"]
    assert table["query"] == "soccer"
    assert [row["_index"] for row in table["data"]] == [2]


@mark.django_db
def test_index_search_groups_matches_by_database(databases):
    SearchTermSynonyms.objects.create(terms="sports, games")
    response = _client().get("/", {"q": "sports", "fragment": "1"})
    results = response.context["results"]
    assert [(r.db.slug, r.count) for r in results] == [("seniors", 1), ("youth", 1)]
    assert "?q=sports" in results[0].url
    # Chess matched through its description, so that is shown as the reason.
    assert results[0].hits[0]["column"] == "Description"
    assert b"<html" not in response.content  # only the results fragment


@mark.django_db
def test_index_without_query_lists_databases(databases):
    response = _client().get("/")
    assert response.context["results"] == []
    assert len(response.context["databases"]) == 2


@mark.django_db
def test_index_search_matches_database_titles_and_lists_them_first(databases):
    response = _client().get("/", {"q": "senior", "fragment": "1"})
    results = response.context["results"]
    # Every row of "Senior programs" matches through its title.
    assert [(r.db.slug, r.count, r.title_matched) for r in results] == [("seniors", 1, True)]
    assert results[0].title == '<mark class="search-match">Senior</mark> programs'

    # Both titles match, so the one with more matching rows comes first.
    response = _client().get("/", {"q": "programs"})
    assert [(r.db.slug, r.title_matched) for r in response.context["results"]] == [
        ("youth", True),
        ("seniors", True),
    ]


@mark.django_db
def test_index_search_combines_title_and_row_words(databases):
    response = _client().get("/", {"q": "youth soccer"})
    results = response.context["results"]
    assert [(r.db.slug, r.count) for r in results] == [("youth", 1)]


@mark.django_db
def test_index_search_orders_databases_by_where_rows_matched(databases, tmp_path):
    published = Channel.objects.published()

    def create(slug, title, csv):
        db = SpreadsheetDatabase.objects.create(title=title, slug=slug, file=SimpleUploadedFile(f"{slug}.csv", csv.encode()))
        db.channels.set([published])

    with override_settings(MEDIA_ROOT=str(tmp_path)):
        # Alphabetically first, but "chess" is only in its second column.
        create("clubs", "Clubs", "Name,Description\nBoard games,Chess and more\nCards,Chess too\n")
        # "chess" in the first column of two rows: beats Senior programs' one.
        create("tournaments", "Tournaments", "Name,Description\nChess open,Yearly\nChess cup,Monthly\n")
        response = _client().get("/", {"q": "chess"})
    assert [r.db.slug for r in response.context["results"]] == ["tournaments", "seniors", "clubs"]
