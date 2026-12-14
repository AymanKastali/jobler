"""The Job: one real opening, made of one or more Listings.

Until Deduplication every Job has exactly one Listing. A Job still holds a collection, so the
store keeps its shape when Deduplication arrives; Deduplication then replaces the rule that the
first Listing supplies the Job's details.
"""

from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser

from jobler.contexts.job_discovery.listing import Listing, Salary, Workplace


@dataclass(frozen=True)
class Job:
    """One real opening, showing its first Listing's details and every Listing's Attribution."""

    listings: tuple[Listing, ...]

    def __post_init__(self) -> None:
        """Refuse a Job with no Listings: an opening nobody reported does not exist."""
        has_no_listings = not self.listings
        if has_no_listings:
            message = "listings must hold at least one Listing"
            raise ValueError(message)

    @property
    def title(self) -> str:
        return self._first_listing.title

    @property
    def company(self) -> str:
        return self._first_listing.company

    @property
    def location(self) -> str:
        return self._first_listing.location

    @property
    def description(self) -> str:
        return self._first_listing.description

    @property
    def description_text(self) -> str:
        """The description as plain text: Sources send HTML, and the stored description stays so."""
        return _plain_text(self.description)

    @property
    def text(self) -> str:
        """The Job text that retrieval, Rerank and the Judge read."""
        return format_job_text(self, self.description_text)

    @property
    def keyword_text(self) -> str:
        """The plain text the keyword Filters search: no markup, and no labels of its own."""
        return f"{self.title} {self.company} {self.location} {self.description_text}"

    @property
    def posted_at(self) -> datetime:
        return self._first_listing.posted_at

    @property
    def countries(self) -> tuple[str, ...]:
        return self._first_listing.countries

    @property
    def is_restricted_to_unknown_countries(self) -> bool:
        return self._first_listing.is_restricted_to_unknown_countries

    @property
    def workplace(self) -> Workplace:
        return self._first_listing.workplace

    @property
    def salary(self) -> Salary | None:
        return self._first_listing.salary

    def has_expired_by(self, now: datetime) -> bool:
        """Whether every Listing has expired by now: one live Listing keeps the opening open."""
        return all(listing.has_expired_by(now) for listing in self.listings)

    @property
    def attributions(self) -> tuple[Attribution, ...]:
        """The "via [Source]" link of every Listing, in the Listings' order."""
        return tuple(
            Attribution(source=listing.source, url=listing.url) for listing in self.listings
        )

    @property
    def _first_listing(self) -> Listing:
        return self.listings[0]


def format_job_text(job: Job, description: str) -> str:
    """The Job text's layout: title, company and location, then the given description."""
    return f"{job.title}\nCompany: {job.company}\nLocation: {job.location}\n\n{description}"


def _plain_text(html: str) -> str:
    """The text of the HTML, one line per block, with every run of spaces collapsed."""
    parser = _TextCollector()
    parser.feed(html)
    parser.close()
    collapsed_lines = (" ".join(line.split()) for line in parser.text().splitlines())
    return "\n".join(line for line in collapsed_lines if line)


class _TextCollector(HTMLParser):
    """Keeps the text of an HTML document, unescaped, and ends a line at each block tag."""

    _BLOCK_TAGS = frozenset({"p", "br", "li", "div", "h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._pieces: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:  # noqa: ARG002 - HTMLParser's signature
        self._end_line_at_block(tag)

    def handle_endtag(self, tag: str) -> None:
        self._end_line_at_block(tag)

    def handle_data(self, data: str) -> None:
        self._pieces.append(data)

    def text(self) -> str:
        return "".join(self._pieces)

    def _end_line_at_block(self, tag: str) -> None:
        if tag in self._BLOCK_TAGS:
            self._pieces.append("\n")


@dataclass(frozen=True)
class Attribution:
    """The visible "via [Source]" link that one Listing's Source Terms require."""

    source: str
    url: str
