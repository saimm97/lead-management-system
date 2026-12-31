"""Decide whether a job is a remote role a US-based candidate may take.

Eligible scopes:
  us                  remote, US only (or the description says US-based / US work authorisation)
  us_canada           remote, US and Canada
  americas            remote, the Americas (AMER)
  worldwide           remote, and the posting explicitly says worldwide / anywhere / global
  remote_unspecified  remote, but the posting names no place at all ("Remote", "Distributed")
  europe_us           European posting that explicitly names US candidates too

Everything else (on-site, hybrid, Canada only, a non-US country or region only) is rejected with a reason.
A posting labelled "Remote" whose text asks for office days or commuting is treated as hybrid.
The rules are conservative: when the text does not clearly allow US candidates, the job is rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.services.ai_pipeline import WORLDWIDE, job_countries

_REMOTE = re.compile(r"\b(remote|distributed|work from (home|anywhere)|anywhere|worldwide|telecommut\w*)\b", re.I)
_OTHER_REGION = re.compile(
    r"\b(apac|latam|latin america|central america|caribbean|asia|asia[- ]pacific|southeast asia|africa|middle east|mena|"
    r"south america|oceania|anz|emea|europe|eu)\b",
    re.I,
)
# "<somewhere> only" in a location ("Latin America Only", "Europe Only", "USA Only").
_ONLY = re.compile(r"([A-Za-z][A-Za-z .&/,-]{1,40}?)\s*[-(]?\s*only\b", re.I)
_ONSITE_ONLY = re.compile(r"\b(on-?site|in[- ]office|hybrid)\b", re.I)
_WORLDWIDE_EXPLICIT = re.compile(r"\b(worldwide|anywhere|global(ly)?|all countries|any country|international)\b", re.I)
_AMERICAS = re.compile(r"\b(amer|americas|north (and|&) south america)\b", re.I)

# Sentences in the description that limit who can apply. Checked sentence by sentence.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+|\s+•\s+")
_LIMIT_VERB = re.compile(
    r"\b(based|located|living|reside|residing|residents?|remote) (in|from|within)\b|\bmust be (in|from)\b|"
    r"\b(only|exclusively) (open|available|hiring|accepting)\b|\b(candidates?|applicants?|talent) (from|in|based in|located in)\b|"
    r"\bhiring (in|from)\b|\bfully remote from\b|\bwork(ing)? from (anywhere )?in\b",
    re.I,
)
_NON_US_PLACE = re.compile(
    r"\b(latam|latin america|south america|central america|eastern europe|western europe|europe|european union|eu|uk|"
    r"united kingdom|emea|apac|asia|asia[- ]pacific|africa|middle east|india|pakistan|philippines|brazil|mexico|argentina|"
    r"colombia|chile|peru|uruguay|costa rica|poland|portugal|spain|germany|france|netherlands|romania|ukraine|serbia|"
    r"bulgaria|turkey|türkiye|turkiye|egypt|nigeria|kenya|south africa|australia|new zealand|vietnam|indonesia|bangladesh|"
    r"sri lanka|nepal|canada|ireland|israel|singapore|japan|china|korea|taiwan|malaysia|thailand)\b",
    re.I,
)
_NOT_A_LIMIT = re.compile(
    r"privacy|gdpr|data protection|salary|pay range|compensation|benefit|office|headquarter|founded|customers|clients|users|"
    r"investors|team members|employees in|offices in|we have|our team|operations in|presence in|markets? in",
    re.I,
)
_US_IN_SENTENCE = re.compile(
    r"\b(united states|u\.s\.a?\.?|usa|(?-i:US)|(?<!latin )(?<!south )(?<!central )america|north america|americas)\b", re.I
)
_NON_US_TIMEZONE = re.compile(
    r"\b(cet|cest|eet|eest|wet|west|gmt|bst|ist|pkt|sgt|aest|aedt|jst|european (business )?(hours|time ?zones?)|"
    r"asian time ?zones?|(utc|gmt) ?\+ ?\d{1,2})\b",
    re.I,
)
_TIMEZONE_LIMIT = re.compile(r"(±|\+/-|\+-|within|overlap|required|must|located in|based in|unable|only|working hours|business hours)", re.I)
_US_TIMEZONE = re.compile(r"\b(est|edt|pst|pdt|cst|cdt|mst|mdt|et|pt|ct|mt|eastern|pacific|central|mountain|us time ?zones?|americas)\b|(utc|gmt) ?[-−–] ?[3-9]\b", re.I)
_LISTED_LOCATIONS = re.compile(r"(relocate|be located|located) (to|in) (one of )?(the|our) (advertised|listed|posted|hub) (locations?|offices?|cities)", re.I)
_US_REQUIRED = re.compile(
    r"\b(must|should|need to) (be )?(based|located|reside|live|living) (in|within) the (us|u\.s\.|united states)\b|"
    r"\bus[- ]based (candidates|applicants|only|employees|role)\b|\b(authori[sz]ed|eligible|legally able) to work in the (us|u\.s\.|united states)\b|"
    r"\b(us|u\.s\.|united states) (residents|citizens|persons) only\b|\bopen to (us|u\.s\.|united states)[- ]based\b|"
    r"\b(anywhere|remote) (in|within) the (us|u\.s\.|united states|continental us|contiguous us)\b",
    re.I,
)


_ROLE_BASED_IN = re.compile(r"\b(position|role|job|opportunity) is based in (the )?([A-Za-zÀ-ÿ ]{3,30})", re.I)
_REGION_BASED = re.compile(r"\b(emea|apac|latam|europe|eu|uk|asia)[- ]based\b", re.I)
_US_STATE_BASED = re.compile(
    r"\b(based|located|live|living|reside|residing) in (one of the following (us )?states|a state where|"
    r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|"
    r"indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|"
    r"nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|oregon|"
    r"pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|wisconsin|wyoming)\b|"
    r"\bmust live in a (us )?state\b|\b(eligible|approved|supported) (us )?states\b",
    re.I,
)
_US_HOURS_REQUIRED = re.compile(
    r"\b(must|need to|should|required to) be (in|within|located in|based in|available in|available during) (the )?"
    r"(eastern|central|mountain|pacific|est|cst|mst|pst|et|ct|pt|us|u\.s\.)( or (eastern|central|mountain|pacific))? (time ?zones?|hours|business hours)\b|"
    r"\b(east|west)( ?/ ?(east|west))? coast (time|hours)\b|\b(est|pst|cst|et|pt|eastern|pacific) (business |working )?hours\b",
    re.I,
)
_NORTH_AMERICA_REQUIRED = re.compile(r"\b(based|located|reside|residing|live|living) in north america\b", re.I)


def description_limit(description: str) -> str | None:
    """A reason when the posting body limits applicants to a non-US region or time zone, else None."""
    for sentence in _SENTENCE_SPLIT.split(description or ""):
        text = sentence.strip()
        if len(text) < 8 or len(text) > 400:
            continue
        if _LISTED_LOCATIONS.search(text):
            return "tied to the listed office locations"
        based = _ROLE_BASED_IN.search(text)
        if based and _NON_US_PLACE.search(based.group(3)) and not _US_IN_SENTENCE.search(based.group(3)):
            return f"position is based in {based.group(3).strip()[:30]}"
        region = _REGION_BASED.search(text)
        if region and not _NOT_A_LIMIT.search(text):
            return f"description asks for {region.group(1).upper()}-based people"
        if _NOT_A_LIMIT.search(text):
            continue
        place = _NON_US_PLACE.search(text)
        if place and _LIMIT_VERB.search(text) and not _US_IN_SENTENCE.search(text):
            return f"description limits applicants to {place.group(1)}"
        zone = _NON_US_TIMEZONE.search(text)
        if zone and _TIMEZONE_LIMIT.search(text) and not _US_TIMEZONE.search(text):
            return f"description requires the {zone.group(0).upper()} time zone"
    return None


# Text in the posting body that turns a "remote" label into a hybrid or on-site job.
_DESC_NOT_REMOTE = re.compile(
    r"(\bthis (is a |role is |position is )?(hybrid|on-?site|in-office) (role|position|job)\b|"
    r"\b(hybrid|on-?site) (work )?(schedule|model|arrangement)\b|"
    r"\b(\d|one|two|three|four) (days?|times) (a|per|each) week (in|at|from) (the|our|an?) (office|hq|headquarters)\b|"
    r"\bin[- ](the[- ])?office (\d|one|two|three|four) days\b|"
    r"\bmust (be able to )?(commute|work on-?site|work from (our|the) office)\b|"
    r"\bwithin commuting distance\b|"
    r"\brelocation (to [A-Z][a-z]+ )?(is )?required\b|\bmust (be willing to )?relocate\b)",
    re.I,
)
_US_NAMES = re.compile(
    r"\b(united states|u\.?s\.?a\.?|u\.s\.?|us|(?<!latin )(?<!south )(?<!central )america|north america|usca|us/canada|us & canada)\b",
    re.I,
)
_US_STATE_OR_CITY = re.compile(
    r",\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b"
)

_US_STATE_NAMES = re.compile(
    r"\b(alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|"
    r"indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|"
    r"montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|oklahoma|"
    r"oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|virginia|washington|"
    r"west virginia|wisconsin|wyoming|district of columbia|mclean|mc lean)\b",
    re.I,
)
# Words a remote location may contain that name no place. Anything else unrecognised is treated as a
# place we do not know, and the job is rejected rather than assumed to be worldwide.
_GENERIC_WORDS = {
    "remote", "remotely", "distributed", "anywhere", "worldwide", "global", "globally", "world", "the", "in", "of",
    "from", "home", "work", "working", "fully", "first", "friendly", "based", "flexible", "wfh", "telecommute",
    "telecommuting", "or", "and", "any", "all", "select", "locations", "location", "timezone", "timezones", "time",
    "zone", "zones", "hours", "team", "optional", "across", "within", "multiple", "countries", "country", "amer",
    "americas", "utc", "gmt", "est", "pst", "cst", "mst", "et", "pt", "ct", "mt", "overlap", "preferred",
    "international", "nomad", "digital", "office", "hq", "headquarters", "with", "some", "travel", "eligible",
    "available", "open", "to", "candidates", "people", "residents", "us", "usa", "only",
}
# Phrases that shut US candidates out, wherever they appear in the posting.
_EXCLUDED = re.compile(
    r"(not (open|available|eligible) (to|for) (candidates|applicants)? ?(in|from|based in) (the )?(us|u\.s\.|united states)|"
    r"(must|should) (reside|be (based|located|resident)|live) in (the )?(eu|european union|uk|united kingdom|emea|europe|germany|france|spain|poland|portugal|netherlands|ireland|india|brazil)|"
    r"\b(eu|uk|emea|apac|latam|europe|european)[- ](only|residents only|based only)\b|"
    r"no (us|u\.s\.) (candidates|applicants)|"
    r"unable to (hire|employ|sponsor).{0,40}(in the )?(us|united states))",
    re.I,
)
_US_OPEN = re.compile(
    r"(open to (candidates|applicants|people)?\s*(located |based |residing )?(in|from) (the )?(us|u\.s\.|united states)|"
    r"(us|united states)( or | and |, | / )(canada|europe|eu|uk)|"
    r"(europe|eu|uk|emea)( or | and |, | / )(us|united states|north america|americas)|"
    r"eligible to work in the (us|united states)|"
    r"(us|united states|north america) time ?zones?)",
    re.I,
)
_EUROPE = re.compile(
    r"\b(europe|european|eu|emea|uk|united kingdom|germany|france|spain|portugal|poland|netherlands|ireland|italy|"
    r"sweden|norway|denmark|finland|belgium|austria|switzerland|romania|czech|serbia|slovenia|ukraine)\b",
    re.I,
)
_NON_US_COUNTRIES = {
    "United Kingdom", "India", "Germany", "France", "Netherlands", "Ireland", "Singapore", "Australia", "Japan",
    "South Korea", "Spain", "Brazil", "Mexico", "Poland", "Sweden", "Israel", "Serbia", "Switzerland", "Norway",
    "Iceland", "Argentina", "Peru", "Turkey", "Vietnam", "Taiwan", "Italy", "Portugal", "Belgium", "Austria",
    "Denmark", "Finland", "Czech Republic", "Romania", "Ukraine", "China", "Hong Kong", "United Arab Emirates",
    "New Zealand", "Indonesia", "Philippines", "Thailand", "Colombia", "Chile", "Costa Rica", "Slovenia",
}
_EUROPEAN_COUNTRIES = {
    "United Kingdom", "Germany", "France", "Netherlands", "Ireland", "Spain", "Poland", "Sweden", "Serbia",
    "Switzerland", "Norway", "Iceland", "Italy", "Portugal", "Belgium", "Austria", "Denmark", "Finland",
    "Czech Republic", "Romania", "Ukraine", "Slovenia",
}


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    scope: str  # us | us_canada | worldwide | europe_us | rejected
    reason: str
    countries: tuple[str, ...] = ()


def _reject(reason: str, countries: list[str] | None = None) -> Eligibility:
    return Eligibility(False, "rejected", reason, tuple(countries or ()))


def classify(
    location: str,
    *,
    workplace_type: str | None = None,
    is_remote: bool | None = None,
    title: str = "",
    description: str = "",
    secondary_locations: list[str] | None = None,
    country_codes: list[str] | None = None,
) -> Eligibility:
    """Classify one posting. `description` is plain text; only the first 8,000 characters are read."""
    location = (location or "").strip()
    extra = [s.strip() for s in (secondary_locations or []) if s and s.strip()]
    place = " | ".join([location, *extra]).strip(" |")
    wtype = (workplace_type or "").strip().lower()
    desc = (description or "")[:8000]

    # 1. Remote only.
    if wtype in {"onsite", "on-site", "on_site", "hybrid"} or is_remote is False:
        return _reject("not remote")
    remote = wtype == "remote" or is_remote is True or bool(_REMOTE.search(place)) or bool(_REMOTE.search(title))
    if not remote:
        return _reject("not remote")
    if _ONSITE_ONLY.search(place) and wtype != "remote":
        return _reject("hybrid or on-site")
    if wtype != "remote" and _DESC_NOT_REMOTE.search(desc):
        return _reject("posting asks for office days or relocation")

    # 2. Explicit exclusions in the location or the posting.
    if _EXCLUDED.search(place) or _EXCLUDED.search(desc):
        return _reject("posting excludes US candidates")

    only = _ONLY.search(place)
    if only:
        region = re.split(r"[-–,|(:]", only.group(1))[-1].strip()
        if region and not (_US_NAMES.search(region) or _US_STATE_OR_CITY.search(only.group(1))):
            return _reject(f"restricted to {region[:40]}")

    codes = {c.upper() for c in (country_codes or []) if c}
    countries = job_countries(place, title)
    if codes & {"US", "USA"} and "United States" not in countries:
        countries.append("United States")
    if "CA" in codes and "Canada" not in countries:
        countries.append("Canada")

    us = (
        "United States" in countries
        or bool(_US_NAMES.search(place))
        or bool(_US_STATE_OR_CITY.search(place))
        or bool(_US_STATE_NAMES.search(place))
    )
    if us and "United States" not in countries:
        countries = [c for c in countries if c != WORLDWIDE] + ["United States"]
    canada = "Canada" in countries or bool(re.search(r"north america|\busca\b", place, re.I))
    if canada and us and "Canada" not in countries:
        countries.append("Canada")

    # 3. Worldwide.
    if WORLDWIDE in countries and not (set(countries) - {WORLDWIDE}) and us:
        if re.search(r"north america|us\s*(/|&|and)\s*canada|usca", place, re.I):
            return Eligibility(True, "us_canada", "remote, North America", ("United States", "Canada"))
        return Eligibility(True, "us", "remote, US", ("United States",))
    if WORLDWIDE in countries and not (set(countries) - {WORLDWIDE}):
        unknown = [w for w in re.findall(r"[a-z]{2,}", place.lower()) if w not in _GENERIC_WORDS]
        if unknown and not (_EUROPE.search(place) or _OTHER_REGION.search(place)):
            return _reject(f"unrecognised location: {' '.join(unknown)[:60]}", countries)
        if not us and (_EUROPE.search(place) or _OTHER_REGION.search(place)):
            if _EUROPE.search(place) and (_US_OPEN.search(desc) or _US_OPEN.search(place)):
                return Eligibility(True, "europe_us", "european posting open to US candidates", tuple(countries))
            return _reject("regional posting without explicit US eligibility", countries)
        return _broad(place, desc, countries)

    # 4. US and/or Canada named.
    if us and canada:
        return Eligibility(True, "us_canada", "remote, US and Canada", tuple(countries))
    if us:
        others = [c for c in countries if c in _EUROPEAN_COUNTRIES]
        if others:
            return Eligibility(True, "europe_us", "european posting that names the US", tuple(countries))
        return Eligibility(True, "us", "remote, US", tuple(countries))
    if canada:
        return _reject("Canada only, US not named", countries)

    # 5. Europe (or any other region) only when US candidates are named explicitly.
    european = bool(set(countries) & _EUROPEAN_COUNTRIES) or bool(_EUROPE.search(place))
    if european or set(countries) & _NON_US_COUNTRIES:
        if european and (_US_OPEN.search(desc) or _US_OPEN.search(place)):
            return Eligibility(True, "europe_us", "european posting open to US candidates", tuple(countries))
        return _reject("non-US region without explicit US eligibility", countries)

    # 6. A non-US region (LATAM, APAC, Africa ...) without any country named.
    if _OTHER_REGION.search(place):
        return _reject("non-US region", countries)

    # 7. Generic "Remote" with no place at all; a place name we do not recognise is rejected.
    unknown = [w for w in re.findall(r"[a-z]{2,}", place.lower()) if w not in _GENERIC_WORDS]
    if unknown:
        return _reject(f"unrecognised location: {' '.join(unknown)[:60]}", countries)
    if not countries:
        return _broad(place, desc, [WORLDWIDE])
    return _reject("unrecognised region", countries)


def _broad(place: str, desc: str, countries: list[str]) -> Eligibility:
    """A remote posting with no single country named: worldwide, the Americas, or not stated.

    The description decides when the location does not: a non-US region or time-zone limit rejects
    the job; a US-only requirement makes it a US job.
    """
    limit = description_limit(desc)
    if limit:
        return _reject(limit, countries)
    if _US_REQUIRED.search(desc) or _US_STATE_BASED.search(desc) or _US_HOURS_REQUIRED.search(desc):
        return Eligibility(True, "us", "remote, description requires US location, work authorisation or US hours", ("United States",))
    if _NORTH_AMERICA_REQUIRED.search(desc):
        return Eligibility(True, "us_canada", "remote, description requires North America", ("United States", "Canada"))
    if _AMERICAS.search(place):
        return Eligibility(True, "americas", "remote, the Americas", ("United States", "Canada"))
    if _WORLDWIDE_EXPLICIT.search(place):
        return Eligibility(True, "worldwide", "remote, open worldwide", (WORLDWIDE,))
    return Eligibility(True, "remote_unspecified", "remote, location not stated", ())
