"""Which job titles and locations count as a match, from prefs.json. Shared by the tracker and tools/probe_boards.py."""
import re

from . import config

P = config.PREFS
TITLE_OK = re.compile(P["titles"]["include"], re.I)
TITLE_BAD = re.compile(P["titles"]["exclude"], re.I)
SENIOR = re.compile(P["titles"]["senior"], re.I)

# Each region: label, points, and the cities that count (commutable cities count as full matches).
REGIONS = [(r["label"], r["points"], re.compile("|".join(r["cities"]), re.I)) for r in P["regions"]]
REMOTE_LABEL, REMOTE_POINTS = "remote", P.get("remote_points", 15)
ANY_CITY = "|".join(c for r in P["regions"] for c in r["cities"])
LOC_OK = re.compile(f"{ANY_CITY}|remote" if ANY_CITY else "remote", re.I)

# US-only: a location naming a foreign place is dropped unless it also names a US place.
LOC_NON_US = re.compile(r"canada|toronto|vancouver|london|uk\b|united kingdom|ireland|dublin|india|bangalore|bengaluru|germany|berlin|france|paris|netherlands|amsterdam|spain|poland|brazil|mexico|japan|tokyo|singapore|australia|sydney|israel|tel aviv|argentina|buenos aires|colombia|chile|portugal|lisbon|romania|hungary|budapest|czech|prague|ukraine|serbia|philippines|vietnam|korea|seoul|china|taiwan|hong kong|new zealand|uae|abu dhabi|dubai|saudi|riyadh|qatar|doha|mena|switzerland|zurich|sweden|stockholm|denmark|copenhagen|italy|milan|munich|indonesia|jakarta|malaysia|thailand|emea|apac|latam|europe", re.I)
US_ANCHOR = re.compile(rf"united states|\bus\b|usa{'|' + ANY_CITY if ANY_CITY else ''}", re.I)


def title_ok(title):
    return bool(TITLE_OK.search(title)) and not TITLE_BAD.search(title)


def loc_ok(loc):
    if not LOC_OK.search(loc):
        return False
    return not (LOC_NON_US.search(loc) and not US_ANCHOR.search(loc))


def is_senior(title):
    return bool(SENIOR.search(title))


def region(loc):
    """(label, points) of the best region a posting offers, in prefs order; remote if none."""
    for label, points, pat in REGIONS:
        if pat.search(loc):
            return label, points
    return REMOTE_LABEL, REMOTE_POINTS
