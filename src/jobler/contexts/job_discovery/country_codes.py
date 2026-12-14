"""Country names read as ISO 3166-1 alpha-2 codes, from a maintained ISO 3166 table."""

import pycountry

# Common names Sources use that the ISO table spells otherwise, casefolded. Kosovo has no ISO
# code; XK is the user-assigned code the European Commission and most APIs use for it.
_COMMON_NAME_CODES = {
    "brunei": "BN",
    "cape verde": "CV",
    "dr congo": "CD",
    "democratic republic of the congo": "CD",
    "ivory coast": "CI",
    "kosovo": "XK",
    "macau": "MO",
    "micronesia": "FM",
    "palestine": "PS",
    "russia": "RU",
    "swaziland": "SZ",
    "turkey": "TR",
    "uk": "GB",
}
# "The Netherlands", "The Bahamas": the table names them without the article.
_LEADING_ARTICLE = "the "


def country_code(name: str) -> str | None:
    """The country's two-letter code, or None when the name is no country the table knows.

    Only exact names, codes and the common names above are read, never a fuzzy guess: a wrong
    country is worse than none.
    """
    folded_name = name.strip().casefold().removeprefix(_LEADING_ARTICLE)
    common_name_code = _COMMON_NAME_CODES.get(folded_name)
    if common_name_code is not None:
        return common_name_code
    try:
        country = pycountry.countries.lookup(folded_name)
    except LookupError:
        return None
    return country.alpha_2
