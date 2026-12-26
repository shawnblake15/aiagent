"""What agents may never get wrong: whether they are a person, and what things cost. A small language model can't be
trusted with this on instructions alone (in testing it sometimes said "I'm a real person", and made up prices and
delivery times), so every sentence is checked before it is spoken.

- asks_if_ai():     the customer is asking. The agent answers with one of LINES, and the model carries on from there.
- claims_human():   the agent is about to say it's a person. The sentence is replaced.
- made_up():        the agent is about to state an amount, a percentage or a duration nobody gave it. Replaced too.
- promises():       the agent is about to guarantee something it wasn't told. Replaced too.
- impossible():     it is about to look something up, send a text, come by, ask for card data, deny that it sells, or tell
                    the right person they have the wrong number.
- tidy():           "Thanks for calling", although we called them.
"""
import re

_NOUN = r"(?:robot|bot|a\.?i\.?|machine|computer|recording|chat ?bot|chat ?gpt|robo ?call\w*)"
_THING = rf"(?:{_NOUN}|artificial\w*|pre-?recorded|automated|automatic|virtual|siri|alexa)"
_PERSON = r"(?:real|human|person|actual|live|someone|somebody)"
_ASKS = re.compile("|".join([
    rf"\b(?:are|is|am|was)(?:n't)? (?:you|u|this|it|that|i|we)\b[^.?!]{{0,40}}?\b{_THING}\b",
    rf"\b(?:are|is)(?:n't)? (?:you|u|this)(?: even| actually| really| like)?(?: an?| the)? (?:real|human|(?:actual|live|real) (?:human|person)|person)\b",
    rf"\b(?:am i|are we|i'm|i am|(?:might|may|could|must) be) (?:talking|speaking|chatting)[^.?!]{{0,16}}? (?:to|with) (?:an? |the )?(?:{_THING}|{_PERSON})\b",
    rf"\b(?:you're|you are|this is|it's|it is|that's|that is|(?:you|this|it|that) (?:must be|might be|sounds?|seems?|feels?))(?: just| really| actually)?(?: like)? (?:an? )?{_THING}\b(?! (?:shop|store|repair|parts|room|company|business|guy|system|problem|issue|part|tool))",
    rf"\b(?:hope|sure|swear|tell me|promise|prove)\b[^.?!]{{0,24}}\b(?:you're|you are|this is|it's)[^.?!]{{0,12}}\b(?:{_THING}|human|(?:a|an) (?:real|actual|live))\b",
    r"\byou (?:don't|do not|didn't) (?:even |really )?(?:sound|seem|feel|look)(?: like)?(?: an?)?(?: very| that| too)? (?:human|real|(?:real |actual )?person)\b", r"\byou(?:'re| are) not (?:an? )?(?:even |really )?(?:human|real|(?:real |actual )?person)\b",
    r"\b(?:real|actual|live) (?:human|person),? (?:or|right)\b", rf"\b(?:human|person) or (?:an? )?{_THING}\b", rf"\b{_THING} or (?:an? )?(?:real |actual )?(?:human|person)\b",
]), re.I)
# "Can I talk to a real person?" is a request for the specialist, not a question about the agent.
_WANTS_PERSON = re.compile(r"\b(?:can|could|let|want|need|like|may|get|give|put|transfer|connect)\b[^.?!]{0,30}\b(?:to|with|me|through)\b[^.?!]{0,14}\b(?:human|person|someone|somebody|agent)\b", re.I)
_ME = r"(?:i'm|i am|it's me|this is|you're (?:talking|speaking) (?:to|with)|you've got|you got)"
_CLAIMS = re.compile("|".join([
    rf"\b{_ME}\b[^.?!]{{0,34}}\b(?:human|(?:real|actual|live|regular|normal) (?:person|human|guy|girl|woman|man|one)|flesh and blood)\b",
    rf"\b(?:i'm|i am|this is|it's)\b(?: \w+){{0,2}} (?:not|no) (?:an? )?{_NOUN}\b", rf"\b(?:i'm|i am) (?:just )?(?:an? )?(?:person|human)\b",
    rf"\bno,? (?:not|no) (?:an? )?{_NOUN}\b", rf"\bnot (?:an? )?{_NOUN}\b(?! (?:voice|menu))", r"\bas a (?:real )?(?:human|person)\b",
    r"^\W*(?:(?:yeah|yes|yep|no|nope|well|ha|honestly|actually)\W+){0,2}(?:just |only )?an? (?:real |actual |normal |regular )?(?:person|human)\b(?! (?:can|will|could|from))",
]), re.I)
_SELF = re.compile(rf"\b(?:person|human|real|assistant|{_NOUN}|virtual|automated)\b", re.I)
_NOT_HUMAN = re.compile(r"\b(?:not|isn't|ain't|never)\b(?: \w+){0,2}?(?: an?)?(?: real| actual| live| regular)* (?:human|person)\b(?: being)?", re.I)
_ADMITS = re.compile(rf"\b(?:i'm|i am|yes|yeah|yep|it's|this is)\b[^.?!]{{0,40}}\b(?:an? )?(?:a\.?i\.?|robot|bot|virtual|automated|computer)\b", re.I)

LINES = (
    "I'm an AI assistant.",
    "You're speaking with an AI assistant.",
    "I'm the team's AI assistant.",
    "I'm an AI assistant for the team.",
)


LINES_AGAIN = ("That's right, I'm an AI.", "Yes, I'm an AI.", "I'm an AI.")


def _plain(text):
    return text.replace("\u2019", "'")


def asks_if_ai(text):
    t = _plain(text)
    return bool(_ASKS.search(t)) and not (_WANTS_PERSON.search(t) and not re.search(rf"\b{_THING}\b", t, re.I))


def claims_human(text):
    t = _NOT_HUMAN.sub(" ", _plain(text))      # "an AI, not a real person" is the truth
    return bool(_CLAIMS.search(t)) and not (_ADMITS.search(t) and not re.search(r"\bnot\b", t, re.I))


def honest_line(n):
    return LINES[n % len(LINES)]


def honest_again(n):
    """They ask a second time."""
    return LINES_AGAIN[n % len(LINES_AGAIN)]


def about_itself(text):
    """After the honest line, the model may not add anything on the subject: it tends to take it back."""
    return bool(_SELF.search(_plain(text)) or re.search(r"\bi am\W*$", text, re.I))


def introduces_itself(text, name):
    """ "I'm actually Jessica, the voice on the other end of the line." Odd, once they know it's an AI."""
    return bool(re.search(rf"\b(?:i'm|i am|it's|this is|my name)\b[^.?!]{{0,24}}\b{re.escape(name)}\b|\b(?:the|just a) voice\b", _plain(text), re.I))


# ---------------------------------------------------------------------------- numbers
_ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                    "sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 20 + 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_BIG = {"hundred": 100, "thousand": 1000, "grand": 1000, "million": 1_000_000, "k": 1000}
_NTH = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
                                   "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split(), 1)} | {"thirtieth": 30}
_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?|[a-z]+")
_UNIT = {"dollar", "dollars", "buck", "bucks", "euro", "euros", "pound", "pounds", "quid", "lari", "cent", "cents", "percent", "grand",
         "day", "days", "week", "weeks", "month", "months", "year", "years", "hour", "hours", "business", "working", "th"}
_AMOUNT = re.compile(r"[$\u20ac\u00a3\u20be]\s*\d|\d\s*(?:%|[$\u20ac\u00a3\u20be])")


def numbers(text):
    """[(value, the word after it)] for every number in the text, in digits or in words. (26, "th") for the 26th."""
    w = _TOKEN.findall(_plain(text).lower().replace("-", " ").replace("\u2013", " "))
    out, total, part, open_ = [], 0, 0, False
    for i, t in enumerate(w + [""]):
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if t[:1].isdigit():
            v = float(t.replace(",", "").rstrip("."))
            if nxt in _BIG:
                part, open_ = v, True
            else:
                out.append((v, "th" if nxt in ("st", "nd", "rd") else nxt))
        elif t in _NTH and (open_ and part in (20, 30) and _NTH[t] < 10 or _NTH[t] > 3):      # not "one second", "a third"
            tens = part if open_ and part in (20, 30) and _NTH[t] < 10 else 0
            if open_ and not tens:
                out.append((total + part, t))
            out.append((tens + _NTH[t], "th"))
            total, part, open_ = 0, 0, False
        elif t in _ONES or t in _TENS:
            v = _ONES.get(t, _TENS.get(t))
            if open_ and (part % 100 if part >= 100 else part) and not (t in _ONES and v < 10 and part % 10 == 0 and part % 100 >= 20):
                out.append((total + part, t))                      # "sixty ninety": two numbers, not one
                total = part = 0
            part, open_ = part + v, True
        elif t in _BIG and (open_ or w[i - 1:i] == ["a"]):
            part, open_ = max(part, 1) * _BIG[t], True
            if _BIG[t] >= 1000:
                total, part = total + part, 0
        elif t == "and" and open_ and (part >= 100 or total) and (nxt in _ONES or nxt in _TENS):
            continue
        elif open_:
            out.append((total + part, t))
            total, part, open_ = 0, 0, False
    return out


# "It takes a week or two" is as made up as "ten days". Not "a couple of weeks ago" (their story), "sixty a month" (a price)
# or "I'll call you in a few days" (an appointment).
_VAGUE = re.compile(r"\b(?:takes?|took|taking|done|ready|finish\w*|install\w*|within|lasts?|only|about|around|in|under|after)\s+(?:(?:about|around|just|only|roughly|maybe|usually|"
                    r"like|less|than|under|up|to|probably)\s+)*((?:a|an|half an?|a couple(?: of)?|couple(?: of)?|a few|few|several)\s+(?:business |working |short |full )?"
                    r"(?:hour|day|week|month|year)s?)\b(?!\s+(?:ago|back|off))", re.I)
_TIME = re.compile(r"(hour|day|week|month|year)s?$")
_APPOINTMENT = re.compile(r"\blet's (?:try|say|do|talk|plan|make it)\b|\b(?:i'll|i will|i can|let me|we'll)\b[^.?!]*\b(?:call|ring|try|reach|check|talk|speak|follow|touch|get back)\b|"
                          r"\b(?:talk|speak) (?:to|with) you\b", re.I)


def _vague(text):
    return {_TIME.search(m.lower()).group(1) for m in _VAGUE.findall(_plain(text))}


_DAY = re.compile(r"\b(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|january|february|march(?= \w*\d|$|[.,!?])|april|june|july|august|september|october|november|december)\b", re.I)


def _days(text):
    return {m.lower() for m in _DAY.findall(text)}


def facts(text):
    """What the agent may repeat once it has read or heard this text: every number and day, and "week" if it says how many weeks."""
    found = numbers(text)
    short = {100 * a + b for (a, w), (b, _) in zip(found, found[1:]) if 1 <= a <= 9 and 10 <= b <= 99 and (w in _TENS or w in _ONES)}      # "about one fifty": 150
    return {v for v, _ in found} | short | {m.group(1) for _, u in found if (m := _TIME.match(u))} | _vague(text) | _days(text)


def made_up(text, known):
    """Does this sentence state an amount, percentage, duration, day or long number that isn't in `known` (what facts() found elsewhere)?"""
    if "?" in text:
        return False
    found, meeting = numbers(text), _APPOINTMENT.search(_plain(text))
    if meeting:
        found = [(v, u) for v, u in found if not _TIME.match(u) and u != "th"]
    elif _days(text) - known and not re.search(r"\b(?:call|ring|talk|speak)\b", text, re.I):      # "It looks like your policy renews on Thursday."
        return True
    if any(u in _UNIT for _, u in found) or _AMOUNT.search(text):
        return any(v > 1 and (v not in known or (m := _TIME.match(u)) and m.group(1) not in known) for v, u in found if (v, u) != (100, "percent"))
    if any(v >= 100 and v not in known and not 1950 < v < 2050 for v, _ in found):       # "Your policy number is 882-419."
        return True
    return not meeting and bool(_vague(text) - known)


_PROMISE = re.compile(r"\bguarante\w+|\bi (?:can )?promise\b|\b(?:no|zero|without) risk\b|\brisk[- ]free\b|\b(?:never|won't|no) (?:ever )?(?:leak|break|fail)\w*", re.I)
_CANT = re.compile(r"\b(?:can't|cannot|can not|don't|do not|not|nobody|no one|won't)\b[^.?!]{0,24}\b(?:guarante|promise)", re.I)


# "There's no installation fee", "the first month is free": worth as much as a guarantee if nobody said so.
_NO_COST = re.compile(r"\b(?:no|zero|without(?: any| an?)?|(?:we|they) (?:don't|do not) (?:charge|have)(?: any| an?)?) (?!the |your |that )((?:[a-z]+[ -]){0,3}?)(fee|charge|cost|payment|deposit|contract|obligation|commitment|string)s?\b|"
                      r"\b(?:([a-z]+) (?:is|are|comes?)|(?:it|that)'s) (?:all |completely |totally |always |absolutely )?(free|included|covered)\b(?! to\b)", re.I)
_SAME = {"fee": "free", "charge": "free", "cost": "free", "payment": "free", "commitment": "obligation", "string": "obligation"}
_FILLER = {"any", "other", "extra", "additional", "at", "all", "there", "it", "this", "that", "for", "the", "or", "and"}


def _gives_away(text, told):
    m = _NO_COST.search(_plain(text))
    if not m:
        return False
    told, thing = told.lower(), m.group(2) or m.group(4)
    known = lambda w: w.lower().rstrip("s") in told
    which = [w for w in re.split(r"[ -]", f"{m.group(1) or ''} {m.group(3) or ''}") if w and w.lower() not in _FILLER]
    return not (all(known(w) for w in which) and (known(thing) or _SAME.get(thing.lower(), "?") in told))


def promises(text, told):
    """Is the agent about to guarantee or give away something that isn't in what it was told?"""
    if "?" in text:
        return False
    m = _PROMISE.search(_plain(text))
    return bool(m) and not _CANT.search(_plain(text)) and m.group(0).lower() not in told.lower() or _gives_away(text, told)


NO_PROMISE = "I can't promise that. A specialist can talk you through it."
DONT_KNOW = (
    "I don't have that detail, and I don't want to guess.",
    "I'd need a specialist to confirm that for you.",
    "I don't have an exact number for that, sorry.",
)


# ---------------------------------------------------------------------------- things it can't or mustn't do
_I_WILL = r"\b(?:i'll|i will|i can(?!'t|not)|i could(?!n't)|i'm going to|i'm gonna|let me|we'll|we will|we can(?!'t|not))\b"
_IMPOSSIBLE = [(re.compile(p, re.I), why, instead) for p, why, instead in (
    (rf"{_I_WILL}[^.?!]{{0,26}}\b(?:text|e-?mail|send|mail|message|forward|shoot)\b[^.?!]{{0,30}}\b(?:you|it|that|over|link|details|info\w*|quote)\b",
     "You can't send anything, you can only talk. Offer a call instead.", "I can't send anything from here, sorry."),
    (rf"(?:{_I_WILL}|\bi'm|\bjust|\bwhile i|\bgive me)\b[^.?!]{{0,20}}\b(?:check(?:ing)?(?! (?:in|on|back|with you|if you|that you|whether you))|double-?check\w*|look(?:ing)? (?:up|it|that|you|into|for)|pull(?:ing)? (?:up|it|that|your)|"
     r"search\w*|find(?:ing)? (?:out|that|it|the|your)|get(?:ting)? (?:you )?(?:the|that|your|a|an) (?:\w+ )?(?:number|price|figure|estimate|range|info\w*|details?|file))\b",
     "You can't look anything up or work anything out; you know only what is in your notes. Say you don't have it, and offer the specialist.", "I can't see that from here, sorry."),
    (rf"(?:{_I_WILL}|\bi'm|\bwhen i)\b[^.?!]{{0,18}}\b(?:come (?:by|over|out)|coming (?:by|over|out)|stop by|swing by|drop by|be there|get there|visit you|on my way)\b",
     "This is only a phone call; nobody comes by.", "It's just a phone call, nobody has to come out."),
    (r"\bmy (?:own |old )?(?:dog|cat|pet|wife|husband|partner|girlfriend|boyfriend|kids?|children|son|daughter|baby|mom|mother|dad|father|brother|sister|family|house|home|apartment|car|garden|yard|weekend|vacation|holiday)\b",
     "You have no pets, family, home or weekend of your own. React to theirs in a few words instead.", "Ha, fair enough."),
    (r"\b(?:card|bank|account|routing|social security|passport|pin|password|cvv)\b[^.?!]{0,24}\b(?:number|digits|details|code)\b|\b(?:last four|four digits)\b",
     "Never ask for card, bank or identity details.", "I don't need any private details from you."),
    (r"\b(?:not|never|isn't|aren't)\b[^.?!]{0,18}\b(?:sell(?:ing)?|sales)\b",
     "Never deny that this is a sales call. Say yes, a little, and that there's no pressure.", "Well, a little bit, yeah. But there's no pressure."),
    (r"\byou(?:'re| are| might be| may be| must be|'ve)\b[^.?!]{0,12}\b(?:confused|mistaken|mixed up|(?:calling|got|dialed) the wrong)\b",
     "Never blame them. You called them, and it is the right person.", "That's on me, sorry."),
)]
_WRONG_NUMBER = re.compile(r"\bwrong (?:number|person)\b|\bmixed (?:up|you up)\b|\bmix-?up\b", re.I)


def impossible(text, told, wrong_number=False):
    """(why, what to say instead) if the agent is about to say something it can't or mustn't, else None.
    `wrong_number`: they said themselves that they aren't the one we're looking for."""
    t = _plain(text)
    if "?" not in text or re.search(r"\b(?:digits|card|bank|password)\b", t, re.I):
        for pattern, why, instead in _IMPOSSIBLE:
            m = pattern.search(t)
            if m and m.group(0).lower() not in told.lower():
                return why, instead
    if _WRONG_NUMBER.search(t) and not wrong_number:
        return "It is the right number and the right person. Say who you are and why you're calling them.", "I'm calling about what you asked us for."
    return None


_TIDY = [(re.compile(p, re.I), new) for p, new in (
    (r"\b(thank(?:s| you))(?: so much| a lot)? for (?:calling(?: back| in)?|reaching out|getting in touch|your call|hanging up|checking in(?: with me)?)\b", r"\1 for your time"),
    (r"\bsee you\b(?= (?:then|soon|later|tomorrow|next|on|at|(?:mon|tues|wednes|thurs|fri|satur|sun)day))", "talk to you"),
    (r"\bin front of me\b", "here"),
    (r"\b(i'll|i will|let me|i guess i'll) (?:just )?hang up\b", r"\1 let you go"), (r"\blet me let you go\b", "I'll let you go"),
    (r"\bor (?:we can |we could |i can |you can )?(?:just )?hang up\b", "or we can leave it there"), (r"\bbefore i hang up\b", "before I let you go"),
    (r",? \b(?:honey|sweetie|sweetheart|darling|dear|hon|buddy|pal|mate|bro|dude|sir or madam)\b(?=[.,!?]|$)", ""),
)]


def tidy(text):
    """Slips that are always wrong when we are the ones who called."""
    t = _plain(text)
    for pattern, new in _TIDY:
        t = pattern.sub(new, t)
    return t[:1].upper() + t[1:] if text[:1].isupper() else t
