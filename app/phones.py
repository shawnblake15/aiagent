"""Phone numbers: one way to store them (E.164, like +995555123456), how to show them, and what time it is there."""
import datetime as dt
import re
from zoneinfo import ZoneInfo

import phonenumbers
from phonenumbers import timezone

# What a spreadsheet makes of a long number, and dates: digits that must never be dialled.
SHORTENED = re.compile(r"\d([.,]\d+)?E\+?\d+", re.I)
_DATE = re.compile(r"((19|20)\d\d([-/.])\d\d?\3\d\d?|\d\d?([-/.])\d\d?\4(19|20)\d\d)([T ].*)?")
# Where an area code doesn't settle the time zone, the one most people there live in.
_MAIN_ZONES = ("America/New_York", "Europe/London", "Europe/Lisbon")


def normalize(raw, country="US"):
    """The full number, or "" if it can't be read for certain. Without + or 00 it is taken as a number of `country`."""
    raw = str(raw or "").strip()
    if re.fullmatch(r"\d+\.0", raw):       # Excel turns numbers into floats
        raw = raw[:-2]
    if SHORTENED.fullmatch(raw) or _DATE.fullmatch(raw):
        return ""
    if m := re.match(r"\D*(\d\W*){7,}", raw):       # leave out what follows the number: "ext 12", "mobile", "(Nino)"
        raw = m[0]
    if n := parse(raw, country, certain=re.match(r"\D*\+", raw)):
        return n
    if m := re.match(r"\D*00(.+)", raw):
        return parse("+" + m[1], None, certain=True)
    # Spreadsheets drop the +, so 995555123456 is most likely +995 555 12 34 56. But 617-555-01234 is a Boston number with
    # one digit too many, not one in Australia.
    digits = re.sub(r"\D", "", raw)
    n = parse("+" + raw, None) if len(digits) > 10 and "+" not in raw else ""
    first = re.search(r"\d+", raw)
    return n if n and (first[0] == digits or phonenumbers.parse(n).country_code == int(first[0])) else ""


def parse(text, country, certain=False):
    """The full number, or "" if there is no such number. `certain`: it was written with its country code, so it may be from a range
    so new that the library doesn't know it yet."""
    try:
        n = phonenumbers.parse(text, country)
    except phonenumbers.NumberParseException:
        return ""
    ok = phonenumbers.is_valid_number(n) or (
        certain and phonenumbers.is_possible_number_with_reason(n) == phonenumbers.ValidationResult.IS_POSSIBLE)
    return phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164) if ok else ""


def key(phone, country="US"):
    """What we store and compare: the full number, or only its digits if it can't be read."""
    phone = phone or ""
    return phone if re.fullmatch(r"\+\d+", phone) else normalize(phone, country) or re.sub(r"\D", "", phone)


def same(a, b):
    """Whether two keys are one number. One without its country code matches every full number that ends with it."""
    if a == b or a[:1] == b[:1] == "+":
        return a == b
    a, b = sorted((a.lstrip("+0"), b.lstrip("+0")), key=len)
    return a == b or len(a) >= 8 and b.endswith(a)


def text(phone):
    """For people to read: +995 555 12 34 56."""
    try:
        return phonenumbers.format_number(phonenumbers.parse(phone or ""), phonenumbers.PhoneNumberFormat.INTERNATIONAL)
    except phonenumbers.NumberParseException:
        return phone or ""


def zone(phone):
    """The IANA time zone of a full number, as far as its area code tells, or ""."""
    try:
        zones = timezone.time_zones_for_geographical_number(phonenumbers.parse(phone or ""))
    except phonenumbers.NumberParseException:
        return ""
    return next((z for z in _MAIN_ZONES if z in zones), zones[0].replace("Etc/Unknown", ""))


def local_time(tz):
    """What the clock says there, like "16:42", or ""."""
    return f"{dt.datetime.now(ZoneInfo(tz)):%H:%M}" if tz else ""
