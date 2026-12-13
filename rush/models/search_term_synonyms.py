import uuid

from django.core.exceptions import ValidationError
from django.db import models


class SearchTermSynonyms(models.Model):
    """
    A group of words or phrases that mean the same thing in search, e.g.
    "money, financial, funding". Searching for any one of them also finds the
    others. Used by the search box on spreadsheet database pages.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, null=False)
    terms = models.TextField(
        help_text=(
            "Comma-separated words or phrases that should find each other in search, "
            'e.g. "money, financial, funding, income". Case and accents are ignored.'
        ),
    )
    last_updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "search term synonyms"
        verbose_name_plural = "search term synonyms"
        ordering = ["terms"]

    @staticmethod
    def parse_terms(text: str) -> list[str]:
        """Split comma-separated terms, collapsing whitespace and dropping blanks and duplicates."""
        terms, seen = [], set()
        for raw in text.split(","):
            term = " ".join(raw.split())
            if term and term.casefold() not in seen:
                seen.add(term.casefold())
                terms.append(term)
        return terms

    @property
    def term_list(self) -> list[str]:
        return self.parse_terms(self.terms)

    def clean(self):
        terms = self.parse_terms(self.terms or "")
        if len(terms) < 2:
            raise ValidationError({"terms": "Enter at least two different terms, separated by commas."})
        self.terms = ", ".join(terms)

    def __str__(self):
        return ", ".join(self.term_list)
