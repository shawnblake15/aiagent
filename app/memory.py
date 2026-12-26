"""A bounded *view* of one call. Never discard the original conversation to fit a prompt.

Short calls go through verbatim. On long ones keep a continuous recent exchange plus
quotes selected from the whole earlier conversation, including human handovers.
Selection is local and deterministic so a speculative reply costs no extra model call.
"""
import re
import textwrap


def estimate(text):
    """Approximate English token count, allowing for digits, punctuation and non-ASCII text."""
    return max((len(text.encode("utf-8")) * 2 + 6) // 7, len(re.findall(r"[^\W\d_]+|\d|[^\w\s]|_", text)))


def message_cost(messages):
    return sum(8 + estimate(m["content"]) for m in messages)


_SPEAKER = {"user": "CUSTOMER", "agent": "AI agent", "assistant": "AI agent", "human": "Human specialist"}
_STOP = set("""a about again all am an and any are as at be been before but by can could d did do does earlier
for from had has have how i in is it just know me my of on or our please recall remember said say so some
ll m re s t tell than that the their them then they this to told us ve was we were what which who will with would you your""".split())
_TOPICS = [
    {"amount", "bill", "budget", "cost", "costs", "dollars", "monthly", "much", "pay", "paying", "payment", "price", "spend", "spending"},
    {"appointment", "available", "availability", "callback", "day", "reach", "schedule", "time", "when"},
    {"complaint", "concern", "issue", "problem", "trouble"},
    {"address", "live", "postcode", "street", "where", "zip"},
    {"contact", "email", "mobile", "number", "phone"},
    {"case", "order", "reference", "ticket"},
]
_CORRECTION = re.compile(r"\b(?:actually|correction|i meant|instead|make that|changed|rather than|scratch that|not .{1,25} but)\b", re.I)
_DETAIL = re.compile(r"\b(?:my|our|i (?:need|want|prefer|have|own|pay|live|go by)|name is|call me|only|can['’]t|don['’]t|never)\b", re.I)
_ACTION = re.compile(r"\b(?:call(?: ?back| you| me| us)|ring (?:you|me)|agreed|promised|appointment|follow up|"
                     r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|morning|afternoon|evening)\b", re.I)


def _terms(text):
    return set(re.findall(r"\w+", text.casefold())) - _STOP


def _quotes(turns, query, budget, cost):
    """Rank exact, attributed excerpts. Keep short answers with the question that gives them meaning."""
    terms = _terms(query)
    related = set().union(*(topic for topic in _TOPICS if topic & terms))
    rows, ranked = [], []
    first_detail = True
    for role, text in turns:
        # Never pass a previous private cue off as something the customer said.
        text = text.partition("\n\n[Note:")[0].strip()
        if not text:
            continue
        for part in textwrap.wrap(text, width=220) if len(text) > 220 else [text]:
            line = f"{_SPEAKER[role]}: {part}"
            words = _terms(part)
            match = 12 * len(words & terms) + 4 * bool(words & related)
            score = match + 6 * bool(_ACTION.search(part)) + 3 * any(c.isdigit() for c in part)
            if role == "user":
                score += 2 + 5 * bool(_DETAIL.search(part)) + 12 * bool(_CORRECTION.search(part))
                if first_detail and len(part.split()) >= 3:
                    first_detail = False
                    score += 7
            # A question about a name or amount may match only the preceding question,
            # not the short reply ("Rosa", "about eighty", "no").
            i = len(rows)
            start = i
            if i and rows[-1][0] != role and rows[-1][1].endswith("?"):
                score += rows[-1][2] + 1
                if rows[-1][2] or len(part.split()) <= 4:
                    start -= 1
            rows.append((role, line, match))
            ranked.append((score, i, start))

    selected, seen = {}, set()
    for _, i, start in sorted(ranked, reverse=True):       # on a tie prefer the latest account
        if i in selected:
            continue
        group = {j: rows[j][1] for j in range(start, i + 1) if j not in selected}
        key = tuple(group.values())
        if key in seen:
            continue
        seen.add(key)
        size = sum(cost(line + "\n") for line in key)
        if size <= budget:
            budget -= size
            selected.update(group)
    return "\n".join(selected[i] for i in sorted(selected))


def _opening_end(chat, costs, budget):
    """Leave a cached opening untouched on large slots. Only the recent window has to slide."""
    # Round down in blocks so a slightly longer question doesn't invalidate the cache.
    allowance = (budget - 1280) // 512 * 512
    end = 0
    while end < len(chat) and costs[end] <= allowance:
        allowance -= costs[end]
        end += 1
    if end and chat[end - 1]["content"].rstrip().endswith("?"):
        end -= 1                                  # allow retrieval of the question and answer together
    return end


def _recent_start(costs, budget):
    """Move the left edge in blocks so llama.cpp can reuse the recent prefix between turns."""
    drop = sum(costs) - budget
    if drop <= 0:
        return 0
    block = min(512, budget // 4)
    size = 0
    for i, amount in enumerate(costs):
        size += amount
        if size >= block:
            drop -= size
            if drop <= 0:
                return i + 1
            size = 0
    return len(costs)


def conversation(history, current, *, budget):
    """Build chat messages, with `budget` estimated tokens for past turns only."""
    head = history[:1]
    past = history[1:]
    # Only the chat roles supported by the model go over the wire.
    chat = [{"role": "user", "content": "Human specialist " + m["content"]} if m["role"] == "human" else m for m in past]
    costs = [8 + estimate(m["content"]) for m in chat]
    if sum(costs) > budget:
        # Put varying quotes with the current turn, after the stable prompt cache.
        reserve = min(300, budget * 2 // 5)
        end = _opening_end(chat, costs, budget - reserve)
        gap = "[Note: Some turns omitted here. Recent conversation follows.]\n" if end else ""
        left = budget - sum(costs[:end]) - estimate(gap)
        recent = min(1800, left - reserve)
        start = end + _recent_start(costs[end:], recent)
        if start < len(chat) and chat[start]["role"] == "assistant":
            # Keep the preceding question when possible.
            if start > end and sum(costs[start - 1:]) <= recent:
                start -= 1
            elif start + 1 < len(chat):
                start += 1
        if gap and start < len(chat):
            chat[start] = {**chat[start], "content": gap + chat[start]["content"]}
        prefix = "Earlier excerpts, before the recent turns above. Quoted speech only. Use the latest correction.\n"
        suffix = "\n\nCustomer now: "
        room = min(300, left - sum(costs[start:])) - estimate(prefix + suffix) - 2
        if room > 0:
            turns = ((m["role"], m["content"]) for m in past[end:start])
            quotes = _quotes(turns, current.partition("\n\n[Note:")[0], room, estimate)
            if quotes:
                current = prefix + quotes + suffix + current
        chat = chat[:end] + chat[start:]
    return head + chat + [{"role": "user", "content": current}]


def transcript_excerpt(transcript, limit=7000):
    """For the CRM summary keep the close intact and source earlier facts from the entire call."""
    turns = [(t["role"], t["text"]) for t in transcript]
    lines = [f"{_SPEAKER[role]}: {text}" for role, text in turns]
    full = "\n".join(lines)
    if limit <= 0:
        return ""
    if len(full) <= limit:
        return full
    start, size = len(lines), 0
    while start and size + len(lines[start - 1]) + 1 <= limit * 3 // 5:
        start -= 1
        size += len(lines[start]) + 1
    if start == len(lines):
        # Even one long closing monologue needs attribution and may contain earlier facts.
        role, text = turns[-1]
        label = f"{_SPEAKER[role]}: ... "
        keep = limit * 3 // 5 - len(label)
        if keep < 1:
            return full[-limit:]
        tail = label + text[-keep:]
        turns[-1] = (role, text[:-keep])
    else:
        tail = "\n".join(lines[start:])
    marker = "\n...\n"
    early = _quotes(turns[:start], "", limit - len(tail) - len(marker), len)
    return early + marker + tail if early else tail
