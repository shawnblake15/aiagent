"""Written text to the words a person would say: "$150/mo from 4:30" -> "a hundred and fifty dollars a month from four thirty".

Voice models guess at digits and symbols, and guess wrong about one time in ten. The transcript keeps the written form.
"""
import re

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
ORDINAL = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}
MONTHS = "January February March April May June July August September October November December".split()
MONTH = {m[:3].lower(): m for m in MONTHS} | {"sept": "September"}
CURRENCY = {"$": ("dollar", "cent"), "£": ("pound", "penny"), "€": ("euro", "cent")}
UNITS = {"kwh": "kilowatt hours", "kw": "kilowatts", "sq ft": "square feet", "sqft": "square feet", "mph": "miles an hour", "lbs": "pounds",
         "lb": "pounds", "hrs": "hours", "hr": "hour", "mins": "minutes", "min": "minutes", "secs": "seconds", "yrs": "years", "km": "kilometers",
         "gb": "gigabytes", "mb": "megabytes", "mbps": "megabits", "k": "thousand", "m": "million"}
PER = {"mo": "a month", "month": "a month", "yr": "a year", "year": "a year", "wk": "a week", "week": "a week", "day": "a day", "hr": "an hour",
       "hour": "an hour", "min": "a minute", "person": "a person", "each": "each"}
WORDS = [(r"\be\.g\.,?", "for example,"), (r"\bi\.e\.,?", "that is,"), (r"\betc\b\.?", "and so on"), (r"\bapprox\b\.?", "about"), (r"\bvs\b\.?", "versus"),
         (r"\bw/o\b", "without"), (r"\bw/(?=\s|\w)", "with "), (r"\bMr\.", "Mister"), (r"\bMrs\.", "Missus"), (r"\bMs\.", "Miz"), (r"\bDr\.(?= [A-Z])", "Doctor"),
         (r"\band/or\b", "and or"), (r"\b24/7\b", "twenty-four seven"), (r"\b1/2\b", "half"), (r"\b1/4\b", "a quarter"), (r"\b3/4\b", "three quarters"),
         (r"\bASAP\b", "as soon as possible"), (r"\bFYI\b", "just so you know"), (r"\b2FA\b", "two-factor authentication")]
# Only initialisms with an unambiguous reading. Names and words such as PIN, ZIP and US are left alone.
_INITIALS = re.compile(r"\b(?:AI|ID|SMS|MMS|PDF|LLC|ETA|DOB|APR|URL|CRM|IVR|OTP|DNC|[ECMP][DS]T|UTC|GMT)\b")


def number(n):
    n = int(n)
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("-" + ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return ONES[n // 100] + " hundred" + (" and " + number(n % 100) if n % 100 else "")
    if n < 10000 and n % 1000 and n % 100 == 0:
        return number(n // 100) + " hundred"                 # 1,500: fifteen hundred
    for size, name in ((10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")):
        if n >= size:
            rest = n % size
            return number(n // size) + " " + name + (" " + number(rest) if rest else "")


def ordinal(n):
    head, sep, last = number(n).rpartition("-") if "-" in number(n) else number(n).rpartition(" ")
    last = ORDINAL.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return head + sep + last


def digits(s):
    """Phone numbers and codes, in groups: 555 0142 -> five five five, zero one four two."""
    groups = [g for g in re.split(r"\D+", s) if g]
    if len(groups) == 1:
        g = groups[0]
        if len(g) == 11 and g.startswith("1"):
            groups = [g[0], g[1:4], g[4:7], g[7:]]
        elif 7 <= len(g) <= 10:
            groups = [g[:-7], g[-7:-4], g[-4:]]
        elif len(g) > 4:
            groups = [g[i:i + 3] for i in range(0, len(g), 3)]
    return ", ".join(" ".join(ONES[int(c)] for c in g) for g in groups if g)


def _email(m):
    address = re.sub(r"\d+", lambda d: " " + digits(d[0]) + " ", m[0])
    return address.replace("@", " at ").replace(".", " dot ").replace("_", " underscore ").replace("-", " dash ")


def _phone(m):
    spoken_number = digits(re.sub(r"\D", "", m["phone"]))
    return spoken_number + (", extension " + digits(m["ext"]) if m["ext"] else "")


def _reference(m):
    """Spell a labelled code, keeping its zeroes and distinguishing a dash from a range."""
    label = m["label"].strip()
    value = m["value"]
    # "Your policy ends in 12 months" and "order 10 more" are quantities.
    if value.isdecimal() and len(value) < 3 and label.lower() in {"order", "ending in", "ends in"}:
        return m[0]
    if label == "#":
        label = "number"
    elif label.lower().rstrip(".:") == "ext":
        label = "extension"
    elif label.lower().rstrip(".:") == "ref":
        label = "reference"
    parts = re.findall(r"\d+|[a-zA-Z]+|-", value)
    code = " ".join(digits(p) if p.isdecimal() else "dash" if p == "-" else " ".join(p.upper()) for p in parts)
    return label + " " + code


def _address(m):
    direction = {"N": "North ", "E": "East ", "S": "South ", "W": "West "}
    return m["house"] + " " + direction.get(m["dir"], "") + m["street"] + _STREETS[m["suffix"]]


def year(n):
    if 2000 <= n < 2010:
        return number(n)
    return number(n // 100) + " " + ("hundred" if n % 100 == 0 else "oh " + ONES[n % 100] if n % 100 < 10 else number(n % 100))


def _decimal(s):
    whole, _, frac = s.replace(",", "").partition(".")
    return number(whole or 0) + (" point " + " ".join(ONES[int(c)] for c in frac) if frac else "")


def _amount(s, sign, scale="", explicit=False):
    one, cent = CURRENCY[sign]
    whole, _, frac = s.replace(",", "").partition(".")
    if scale:
        return f"{_decimal(s)} {scale} {one}s"
    if len(frac) > 2:
        return f"{_decimal(s)} {one}s"
    w, c = int(whole or 0), int((frac + "0")[:2]) if frac else 0
    dollars = ("a hundred" + number(w)[11:] if 100 <= w < 200 else number(w)) + " " + one + ("" if w == 1 else "s")
    if not c:
        return dollars
    # "A hundred and eighty-five fifty" can sound like a single number over the phone.
    if not w or explicit or w >= 100:
        cents = f"{number(c)} {cent if c == 1 else {'penny': 'pence'}.get(cent, cent + 's')}"
        return f"{dollars} and {cents}" if w else cents
    return f"{number(w)} {number(c) if c > 9 else 'oh ' + ONES[c]}"          # $99.95: ninety-nine ninety-five


def _scale(s):
    s = (s or "").lower()
    return {"k": "thousand", "m": "million", "bn": "billion", "b": "billion"}.get(s, s)


def _money(m):
    lo, hi, scale, per = m["lo"], m["hi"], _scale(m["scale"]), (m["per"] or "").lower()
    out = _amount(hi or lo, m["cur"], scale, explicit=bool(hi))
    if hi:
        # Keep both endpoints, including fractional dollars and scaled prices.
        low = _decimal(lo)
        if m["loscale"] or ("." in lo and not scale):
            low = _amount(lo, m["cur"], _scale(m["loscale"]), explicit=True)
        out = low + " to " + out
    if m["minus"]:
        out = "minus " + out
    return out + (" " + PER[per] if per else "")


def _time(m):
    h, mins, half = int(m["h"]), int(m["m"] or 0), (m["ap"] or "").strip().lower().replace(".", "")
    if h > 24 or mins > 59 or (h == 24 and mins) or (half and not 1 <= h <= 12):
        return m[0]
    if h in (0, 24):
        if not mins:
            return "midnight"
        h, half = 12, "am"
    if h > 12:
        h, half = h - 12, "pm"
    out = number(h)
    if mins:
        out += " " + ("oh " + ONES[mins] if mins < 10 else number(mins))
    elif not half:
        out += " o'clock"
    return out + (f" {half[0]}.m." if half else "")


def _date(month, day, yr=None):
    return f"{MONTHS[month - 1]} {ordinal(day)}" + (f", {year(int(yr) if int(yr) > 99 else 2000 + int(yr))}" if yr else "")


def _slash_date(m):
    a, b = int(m[1]), int(m[2])
    return _date(a, b, m[3]) if 1 <= a <= 12 and 1 <= b <= 31 else _date(b, a, m[3]) if 1 <= b <= 12 and 1 <= a <= 31 else m[0]


def _plain(m):
    s = m[0]
    if "." not in s and "," not in s:
        n = int(s)
        if len(s) == 4 and 1900 <= n < 2100:
            return year(n)
        if len(s) >= 5 or (s[0] == "0" and len(s) > 1):
            return digits(s)
    return _decimal(s)


_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_SCALE = r"(?:k|bn|m|b|thousand|million|billion)\b"
_MONEY = re.compile(rf"(?P<minus>(?<!\w)[-−])?(?P<cur>[$£€])\s?(?P<lo>{_NUMBER}|\.\d+)"
                    rf"(?:(?:\s?(?P<loscale>{_SCALE}))?\s?(?:-|–|to)\s?(?P=cur)?(?P<hi>{_NUMBER}|\.\d+))?"
                    rf"(?:\s?(?P<scale>{_SCALE}))?(?:\s?/\s?(?P<per>" + "|".join(PER) + r")\b)?", re.I)
_AP = r"\s?[ap]\.?m\b\.?"
_TIME = re.compile(rf"\b(?P<h>\d{{1,2}})(?::(?P<m>\d\d)|(?={_AP}))(?P<ap>{_AP})?(?!\w)", re.I)
_TIME_RANGE = re.compile(rf"(\b\d{{1,2}}(?::\d\d)?(?:{_AP})?)\s?[-–]\s?(?=\d{{1,2}}(?::\d\d|{_AP}))", re.I)
_MONTHDAY = re.compile(r"\b(" + "|".join(MONTHS) + "|" + "|".join(k.capitalize() for k in MONTH) + r")\.? (\d{1,2})(?:st|nd|rd|th)?\b(?:,? (\d{4}))?")
# Give whichever starts first priority. A ticket can contain a phone-shaped number and a phone can include an extension.
_CONTACT = re.compile(
    r"(?<![\w.])(?P<phone>(?:\+?1[. -]?)?(?:\(\d{3}\)|\d{3})[. -]?\d{3}[. -]?\d{4}|\d{3}[- ]\d{4})"
    r"(?:,?\s*(?:ext(?:ension|\.)?|x)\s*[:#]?\s*(?P<ext>\d{1,8}))?\b"
    r"|(?P<label>\b(?:(?:case|ticket|order|reference|tracking|confirmation|invoice|policy|account)(?: (?:number|ID|code))?"
    r"|ref\.?|ID|code|ending in|ends in|ext(?:ension|\.)?)(?: is|:)?\s+|#\s?)"
    r"(?P<value>(?=[a-z\d-]*\d)[a-z\d]+(?:-[a-z\d]+)*)\b(?![.:,]\d|%)", re.I)
_STREETS = {"St": "Street", "Ave": "Avenue", "Rd": "Road", "Dr": "Drive", "Ln": "Lane", "Blvd": "Boulevard", "Ct": "Court", "Pkwy": "Parkway"}
_ADDRESS = re.compile(r"\b(?P<house>\d{1,5}) (?:(?P<dir>[NESW])\.? )?(?P<street>(?:[A-Z0-9][\w'-]* ){1,4})"
                      r"(?P<suffix>" + "|".join(_STREETS) + r")\b(?:\.(?=[,?!]| [a-z]))?")


def spoken(text):
    t = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').replace("\u2026", "...")
    t = re.sub(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", _email, t)
    t = re.sub(r"\b(?:https?://)?(?:www\.)?([a-z0-9-]+)\.(com|net|org|io|co|ai|info|biz)\b(?:/\S*)?", lambda m: m[1].replace("-", " dash ") + " dot " + m[2], t, flags=re.I)
    t = _ADDRESS.sub(_address, t)
    t = re.sub(r"\b(Apt|Ste)\.? (\d+)([A-Z]?)\b", lambda m: ("Apartment " if m[1] == "Apt" else "Suite ") + m[2] + (" " + m[3] if m[3] else ""), t)
    # Read full dates before a fraction such as 1/2 or the phrase 24/7 can eat part of them.
    t = re.sub(r"\b(\d{4})[-/](0[1-9]|1[0-2])[-/](0[1-9]|[12]\d|3[01])\b", lambda m: _date(int(m[2]), int(m[3]), m[1]), t)
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\b", _slash_date, t)
    for pat, rep in WORDS:
        t = re.sub(pat, rep, t)
    t = _MONEY.sub(_money, t)
    # Speech recognition often returns "3.30 p.m." for "three thirty". Leave decimal amounts alone.
    t = re.sub(rf"\b(0?[1-9]|1[0-2])\.([0-5]\d)(?={_AP})", r"\1:\2", t, flags=re.I)
    t = _TIME_RANGE.sub(r"\1 to ", t)
    t = _TIME.sub(_time, t)
    t = _MONTHDAY.sub(lambda m: _date(MONTHS.index(MONTH[m[1][:3].lower()]) + 1, int(m[2]), m[3]) if 1 <= int(m[2]) <= 31 else m[0], t)
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2}|\d{4}))?\b", _slash_date, t)
    t = _CONTACT.sub(lambda m: _phone(m) if m["phone"] else _reference(m), t)
    t = _INITIALS.sub(lambda m: " ".join(m[0]), t)
    t = re.sub(r"(?<![\w.])\+?\(?\d[\d()\- ]{7,}\d\b", lambda m: digits(m[0]) if sum(c.isdigit() for c in m[0]) >= 7 else m[0], t)
    t = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", lambda m: ordinal(int(m[1])), t)
    t = re.sub(r"(?<=\d)\s?(?:-|–)\s?(?=\d)", " to ", t)
    t = re.sub(r"(?<=\d)\s?%", " percent", t)
    t = re.sub(r"(\d)\s?(" + "|".join(sorted(UNITS, key=len, reverse=True)) + r")\b(?!')", lambda m: f"{m[1]} {UNITS[m[2].lower()]}", t, flags=re.I)
    t = re.sub(r"#\s?(?=\d)", "number ", t)
    t = re.sub(_NUMBER, _plain, t)
    t = t.replace("&", " and ").replace("~", "about ").replace("+", " plus ").replace("=", " equals ").replace("@", " at ")
    t = re.sub(r"\s*[—–]\s*", ", ", t)
    t = re.sub(r"(?<=\w)/(?=\w)", " or ", t)
    return re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s+", " ", t)).strip()
