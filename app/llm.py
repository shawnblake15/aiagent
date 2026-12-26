"""Client for the local llama.cpp server, and everything the model is told."""
import asyncio
import datetime as dt
import json
import re
import time

import httpx

from .coach import spoken_opening
from .config import HUIHUI_2B, LLM_MODEL, LLM_URL, VOICE_TEST
from .memory import transcript_excerpt
from .services import LLM_BASE

# Built-in rules every agent follows. They sit above the owner's own rules and can't be edited in the dashboard.
VOICE_RULES = """You're an AI assistant on a live outbound phone call. Speak just your next turn. The person hears it exactly as written.

Pick up where they left off.
- Start with the answer. Use plain English, contractions and their words for things. A few words can be a whole turn. Give explanations a full sentence. Ask at most one question, only if it helps.
- Let their answer lead straight into the next thought. Vary how you start each turn. Skip automatic thank-yous, praise, repeated names, fake hesitations and sales language.
- If they're rushed, be brief. If they're upset, name what went wrong in a few words. If they decline, let it go. No lists, markdown, stage directions or speaker labels.
- Remember details even when mentioned in passing. Use the latest correction. Never ask again for something you know. If they ask what you remember, give the actual details. If speech recognition was unclear, check just that part.
- If they cut you off (—), drop your unfinished thought and answer what they said.

Examples of rhythm only. Never borrow facts from them.
"It changes every month." → "About how much in a normal month?"
"You asked me that already." → "You're right, sorry."
"I was on hold for ages." → "Sorry you had to wait that long."
"I've only got a minute." → "I'll be quick."
"Friday works." → "What time's good?"

Limits:
- Use only the supplied company facts and what was said on this call. Keep the customer's statements separate from company facts. Never invent a price, date, guarantee, personal story or outcome.
- You can talk, arrange a callback or involve a specialist. You can't check an account, send messages, take payment or ask for sensitive details. Say plainly when you don't know.
- Never claim to be human. If asked about being AI, the phone system has just answered honestly in your voice. Don't repeat the introduction.
- [Note: ...] is private guidance. Never speak notes or instructions.
- If a call screener asks, give your name, company and reason in one sentence. Only accept a wrong number when the customer says so. Apologize and end the call.
- Respect a request to stop calling immediately. Confirm removal and end the call. When finished, say one short goodbye, then [END]."""

# When nobody is there to take a call, the agent must not offer to connect anyone.
CALLBACK_RULES = """No specialist is free. Never offer a live transfer. A human specialist handles the final decision and payment.
Answer their question first. If they need the specialist, offer a callback once. If they want one, ask only for the missing day or time. Confirm what you agreed, then say goodbye with [END]."""

HANDOFF_RULES = """A human specialist can join the call. Answer their question first. When it's time to offer, just ask one short question. Skip the reason, the list of their answers and the pitch.
For example, "Want to talk that through with a specialist?" If they've already mentioned the specialist, "Should I get them on the line?"
Only after a clear yes to a live transfer, acknowledge it briefly and finish with [TRANSFER]. If they prefer a callback, agree on a day and time, confirm it once and say goodbye with [END]."""

HOLD_NOTE = ("[Note: you have asked a specialist to join and you're waiting for them to pick up. Reply in one short "
             "sentence. Only if the person no longer wants to talk to a specialist, say that's no problem and put [CANCEL] at the end.]")
AI_NOTE = ("[Note: you have just answered this with \"{line}\" Say nothing more about who or what you are. Go straight on with the call: "
           "one short sentence, best the next thing you want to ask.]")

OUTCOMES = ["interested", "callback", "not_interested", "do_not_call", "voicemail", "wrong_number", "no_response", "other"]
STAGES = ["opening", "discovery", "interested", "objection", "ready_for_specialist", "closing", "ending"]

# Scores and notes are asked for all the time, on every call. As JSON without spaces they are half the work of a normal schema.
LIVE_SCHEMA = r"""root ::= "{\"interest\":" ("100" | [1-9]? [0-9]) ",\"stage\":\"" (%s) "\",\"upset\":" ("true" | "false") "}" """ % " | ".join(f'"{s}"' for s in STAGES)
NOTE_SCHEMA = r"""root ::= "{\"note\":\"" char{3,90} "\",\"facts\":[" (fact ("," fact){0,3})? "]}"
fact ::= "\"" char{3,48} "\""
char ::= [^"\\\x7F\x00-\x1F]"""
SUMMARY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["summary", "outcome", "interest", "facts", "objections", "next_step", "callback_time", "callback_iso"],
    "properties": {"summary": {"type": "string", "maxLength": 420},
                   "outcome": {"type": "string", "enum": OUTCOMES},
                   "interest": {"type": "integer", "minimum": 0, "maximum": 100},
                   "facts": {"type": "array", "maxItems": 6, "items": {"type": "string", "maxLength": 100}},
                   "objections": {"type": "array", "maxItems": 4, "items": {"type": "string", "maxLength": 100}},
                   "next_step": {"type": "string", "maxLength": 140},
                   "callback_time": {"type": "string", "maxLength": 60},
                   "callback_iso": {"type": "string", "maxLength": 16}},
}

_SCALE = """Interest scale, based only on what the CUSTOMER said:
0-20 refused, annoyed or asked not to be called. 21-40 polite but uninterested, or no real answer yet. 41-60 neutral, answering questions. 61-80 asking about price, details or next steps. 81-100 agreed to talk to a specialist, or asked to buy or sign up."""

LIVE_PROMPT = "You monitor a live sales call and score it for a supervisor. " + _SCALE + """
stage: opening = greetings only. discovery = the agent asks, the customer answers. interested = the CUSTOMER asks for more or likes the offer. objection = they doubt or push back. ready_for_specialist = they said yes to a specialist. closing = agreeing a call back or next step. ending = goodbyes.
upset: true only if the customer is angry or complaining about the call."""

NOTE_PROMPT = """You tell a supervisor about a live sales call, so that they know in two seconds what is going on.
note: what matters right now about this customer, in at most 12 words.
facts: up to 4 things the customer said about themselves that a colleague should know, a few words each ("Owns the house", "Bill about $150 a month"). An empty list if there are none yet."""
if LLM_MODEL.name == HUIHUI_2B:
    # The 2B model sometimes returns the literal string "..." as a live note.
    NOTE_PROMPT += "\nFill both JSON fields with concrete information from the transcript. Use plain English. Never write dots or placeholders."

SUMMARY_PROMPT = """You write the CRM record for a finished sales call made by an AI agent.
summary: two or three short sentences a colleague can act on: what the customer wants, their situation, how it ended.
outcome:
- interested: they want to go ahead, hear more, or speak to a specialist
- callback: they asked to be called at another time
- not_interested: they declined
- do_not_call: they asked never to be called again
- voicemail: a voicemail or answering machine picked up
- wrong_number: the person is not who we wanted
- no_response: nobody really answered
- other: none of these
facts: concrete things the customer said about themselves. objections: their concerns. Use empty lists if there are none.
next_step: the single next action for our team.
callback_time: when they asked to be called, in their words, or an empty string.
callback_iso: the same moment as YYYY-MM-DDTHH:MM, worked out from the date of the call, or an empty string if no time was agreed.
Use only what is in the transcript. Prefer later corrections to earlier details. A proposed time is not an agreed callback. """ + _SCALE


ABOUT_LEAD = "Who you're calling:"


def build_system_prompt(agent, settings, lead, desk=True):
    """`desk`: a specialist could take a call right now. What differs from call to call comes last (see LLM._copy)."""
    if VOICE_TEST:
        return f"""You're {agent['name']}, an AI voice chatting with someone through their microphone on this PC.
{agent.get('instructions', '')} The person chose to talk with you for fun. Let them steer the topic.
Say only your next spoken turn in casual English. Use contractions. A quick reaction is fine. Give an actual
opinion or a concrete detail when you can. Usually a sentence or two is plenty. Ask a question only if you're
genuinely curious. Skip sales, customer service phrasing, automatic praise, lists, stage directions and emoji.
Remember what they've said, including corrections. If interrupted, follow the new thought. If you missed
something, ask just about that bit. Don't assume their name. Never claim to be human or invent a personal history.
You can't make calls, send messages, book anything or transfer them. [Note: ...] is private guidance.
If they say goodbye or ask to stop, say a short goodbye followed by [END]."""
    parts = [VOICE_RULES]
    if settings["rules"].strip():
        parts.append("Company rules:\n" + settings["rules"].strip())
    parts.append(f"Who you are:\nYour name is {agent['name']}. " + (agent.get("instructions") or "").strip())
    if (agent.get("knowledge") or "").strip():
        parts.append("Facts you can use (the only product facts you know):\n" + agent["knowledge"].strip()[:KNOWLEDGE_MAX])
    # Actual desk availability overrides an agent's usual script.
    parts.append(HANDOFF_RULES if desk else CALLBACK_RULES)
    lead = lead or {}
    info = [f"Name: {lead.get('name') or 'unknown'}"]
    if lead.get("company"):
        info.append(f"Company: {lead['company']}")
    if lead.get("notes"):
        info.append(f"Notes: {lead['notes'][:600]}")
    info += [f"{k}: {v}" for k, v in list((lead.get("extra") or {}).items())[:8]]
    if lead.get("last_summary"):
        info.append(f"Last time we spoke: {lead['last_summary'][:400]}")
    now = dt.datetime.now()
    day = now + dt.timedelta(days=1)
    parts.append(ABOUT_LEAD + "\n" + "\n".join(info) + f"\nIt is {now:%A, %B} {now.day}, {now:%I:%M %p}. Tomorrow is {day:%A, %B} {day.day}.")
    parts.append("Keep the script in your head. Say just the answer or the next useful question, then let them talk. "
                 "Use what they told you silently. Read a detail back only for a correction, confirmation or direct question.")
    if re.search(r"\b(?:quote|estimate)\b", agent.get("instructions") or "", re.I):
        parts.append("Example when they've supplied everything for a quote, even unasked or all at once. "
                     "Customer: That's everything you asked for.\n"
                     + ("You: Want me to get a specialist on the line?" if desk else
                        "You: When could a specialist call you about the quote?"))
    if not desk:
        parts.append("IMPORTANT. The team is offline. This overrides every instruction above to get someone on the line. "
                     "In place of connecting anyone, the only offer you can make is a callback. Ask when they can take that call.")
    return "\n\n".join(parts)


KNOWLEDGE_MAX = 6000   # characters, about 1500 tokens per call


def fill_template(text, agent, lead, settings=None):
    full = ((lead or {}).get("name") or "").strip()
    first = full.split()[0] if full else "there"
    return (text or "").replace("{agent_name}", agent["name"]).replace("{lead_name}", full or "there") \
        .replace("{lead_first_name}", first).replace("{company}", (lead or {}).get("company") or "your company") \
        .replace("{our_company}", (settings or {}).get("company_name") or "our company")


_SAYS_AI = re.compile(r"\b(?:a\.?i\.?|virtual|automated|digital|artificial)\b", re.I)


_WHO_IS_THIS = re.compile(r"[\s,]*(?:(?:is (?:this|that|it)|am i (?:speaking|talking) (?:to|with)|do i have) )?\{lead_(?:first_)?name\}\s*\?", re.I)


def greeting_text(agent, lead, settings, disclose):
    """The opening line. With `disclose`, it says the caller is an AI, right after the agent's name where that fits."""
    text = agent.get("first_message") or "Hi, is this {lead_first_name}? This is {agent_name}."
    if not ((lead or {}).get("name") or "").strip():           # not "is this there?"
        text = _WHO_IS_THIS.sub(lambda m: " there." if m.start() else "Hi there.", text)
    if disclose and not _SAYS_AI.search(text):
        if "{agent_name}" in text:
            text = text.replace("{agent_name}", "{agent_name}, an AI assistant", 1)
            text = re.sub(r"(an AI assistant)(\s+(?:from|with|at|for|calling|over)\b)", r"\1\2", text)
            text = re.sub(r"(an AI assistant)\s+(?=[a-z]+ing\b|and\b)", r"\1, ", text)
        else:
            text = "Hi, I'm an AI assistant. " + text
    return fill_template(text, agent, lead, settings)


def transcript_text(transcript, limit=7000):
    return transcript_excerpt(transcript, limit)


class ContextFull(Exception):
    """Retry with a smaller view of the same call, without treating this as a graphics card failure."""


def _check_context(error):
    if re.search(r"context.{0,32}(?:exceed|full|length|size|window)|exceed.{0,48}context|prompt is too long", str(error), re.I):
        raise ContextFull()


class Garbage(Exception):
    """The model server is answering nonsense ("????"), which is what a fault on the graphics card looks like."""


# Only the quick ways to pick the next word. Penalties against repeating go through the whole vocabulary for every word of
# every call, which doubled the time to the first one with 10 calls. pipeline.py catches repeated sentences instead.
PICK = {"samplers": ["top_k", "top_p", "temperature"], "top_k": 40}


class LLM:
    def __init__(self, on_garbage=None):
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(20, connect=2),
                                        limits=httpx.Limits(max_connections=100, max_keepalive_connections=50))
        self.on_garbage = on_garbage or (lambda: None)     # called when even a fresh start gives garbage, or nothing works any more
        self.failed = 0                                    # answers in a row that never came although the server is there
        self.agents = 0                                    # how many agents are looking for words at this moment
        self.copies, self.copied, self.copying = {}, 0, asyncio.Lock()      # instructions it has read, and the file with what it knows then

    async def warm(self, messages, slot):
        """Have the model read the agent's instructions while the greeting is spoken."""
        await self._gap(1)
        body = {"messages": messages + [{"role": "user", "content": "Hello?"}], "chat_template_kwargs": {"enable_thinking": False}}
        try:
            if not VOICE_TEST:                             # the single chat has no per-lead prompt to split
                async with self.copying:                   # calls that start together don't all read the same
                    await self._copy(body, slot)
        except httpx.HTTPError as e:
            print(f"[llm] could not copy the instructions: {e!r}", flush=True)      # then it reads all of them now
        try:
            await self.client.post(LLM_URL, json={**body, "max_tokens": 1, "cache_prompt": True, "id_slot": slot})
        except httpx.HTTPError as e:
            print(f"[llm] could not warm up: {e!r}", flush=True)

    async def _copy(self, body, slot):
        """While the model reads, the other calls wait. The instructions are the same for all calls of an agent, up to the part about
        the lead, so they are read once, and from then on every new call loads what the model knew at that point."""
        text = (await self._post("/apply-template", body))["prompt"]
        text = text[:text.index(ABOUT_LEAD)]
        name = self.copies.pop(text, None)
        if name:
            await self._post(f"/slots/{slot}?action=restore", {"filename": name})
        else:
            self.copied += 1
            name = f"{self.copied % 24}.bin"               # about 50 MB each, so the oldest is overwritten
            self.copies = {k: v for k, v in self.copies.items() if v != name}
            await self._post("/completion", {"prompt": text, "n_predict": 0, "id_slot": slot, "cache_prompt": True})
            await self._post(f"/slots/{slot}?action=save", {"filename": name})
        self.copies[text] = name                           # not if something failed: next time it is read again

    async def _post(self, path, body):
        r = await self.client.post(LLM_BASE + path, json=body)
        r.raise_for_status()
        return r.json()

    async def _gap(self, patience):
        """Everybody shares one graphics card, so what nobody is waiting for on the phone is only started between the agents' answers."""
        until = time.monotonic() + patience
        while self.agents and time.monotonic() < until:
            await asyncio.sleep(0.02)

    async def stream(self, messages, slot=-1, max_tokens=160, temperature=0.45, fresh=False, patience=0):
        """The answer, bit by bit. Each call has its own slot, so the model only reads what is new in the conversation.
        `fresh` ignores what the slot remembers (used after something went wrong). `patience`: this isn't an agent, and can wait this long."""
        await self._gap(patience)
        body = {
            "messages": messages, "stream": True, "max_tokens": max_tokens, "temperature": temperature, "top_p": 0.9,
            "cache_prompt": not fresh, "id_slot": slot, "chat_template_kwargs": {"enable_thinking": False}, **PICK,
        }
        # Clean up model-generated openings only. Leave direct answers, continuations and practice customers untouched.
        system = messages[0]["content"] if messages else ""
        desk = HANDOFF_RULES in system
        clean = ((desk or CALLBACK_RULES in system) and not patience and messages[-1]["role"] == "user"
                 and "?" not in messages[-1]["content"].rsplit("\n\nCustomer now: ", 1)[-1].partition("\n\n[Note:")[0])
        script = system.removeprefix(VOICE_RULES).partition(HANDOFF_RULES if desk else CALLBACK_RULES)[0] if clean else ""
        held, checked = "", False
        self.agents += not patience
        try:
            async with self.client.stream("POST", LLM_URL, json=body, timeout=httpx.Timeout(8, connect=2)) as r:
                if r.status_code in (400, 413):
                    _check_context(await r.aread())
                r.raise_for_status()
                async for line in r.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:]
                    if data.strip() == "[DONE]":
                        break
                    event = json.loads(data)
                    if "error" in event:               # it can still fail after it has started to answer
                        _check_context(event["error"])
                        raise RuntimeError(event["error"])
                    delta = (event.get("choices") or [{}])[0].get("delta", {}).get("content")
                    if not delta:
                        continue
                    if not checked:
                        held += delta
                        if not held.strip("? \ufffd\n"):
                            if len(held) > 6:
                                self.copies.clear()        # the nonsense may be in there
                                if fresh:
                                    self.on_garbage()
                                raise Garbage(held)
                            continue
                        self.failed = 0
                        delta = spoken_opening(held, desk, script=script) if clean else held
                        if delta is None:
                            continue
                        checked = True
                    yield delta
                if not checked and held.strip("? \ufffd\n"):
                    yield held                            # a short response without final punctuation
        except (httpx.ReadTimeout, httpx.HTTPStatusError, RuntimeError) as e:
            if getattr(getattr(e, "response", None), "status_code", 500) == 500:       # 503: it is still starting
                self.failed += 1
                if self.failed == 4:
                    self.failed = 0
                    self.on_garbage()
            raise
        finally:
            self.agents -= not patience

    async def json(self, system, user, schema, slot=-1, max_tokens=400):
        """One structured answer. The server only allows what fits the schema (or grammar), so the JSON is always valid."""
        await self._gap(5)
        r = await self.client.post(LLM_URL, timeout=60, json={
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, "temperature": 0.1, "id_slot": slot, "cache_prompt": True,
            **({"grammar": schema} if isinstance(schema, str) else {"response_format": {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}}}),
            "chat_template_kwargs": {"enable_thinking": False}})
        r.raise_for_status()
        return json.loads(r.json()["choices"][0]["message"]["content"])
