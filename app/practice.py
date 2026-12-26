"""The practice line: simulated customers who pick up, talk back and react, so the whole system (campaigns, 15 lines
at once, scoring, handover to the retention desk) can be tried before a phone provider is connected.

Each customer is a small persona played by the same local LLM, given its own voice, and heard by the agent as real
audio through the full speech pipeline. Practice calls only ever go to practice leads.
"""
import asyncio
import random
import time

import numpy as np

from . import config
from .pipeline import split_tags
from .resample import StreamResampler

HIGH = ["Maria", "Aisha", "Lily", "Nina", "Grace", "Hannah", "Priya", "Elena", "Julia", "Sofia", "Chloe", "Rachel"]
LOW = ["Tom", "Ben", "Sam", "Oscar", "Leo", "Victor", "Daniel", "Marcus", "Kevin", "Aaron", "Ivan", "Hugo"]
FIRST = HIGH + LOW
LAST = ["Lopez", "Becker", "Khan", "Ortiz", "Chen", "Patel", "Walsh", "Novak", "Reed", "Fischer", "Moreau", "Silva", "Grant",
        "Kim", "Rossi", "Hughes", "Berg", "Costa", "Lindqvist", "Price"]
NOTES = ["Filled in the website form last week", "Asked for a callback in the evening", "Compared prices with a competitor",
         "Owns a three-bedroom house", "Downloaded the brochure", "Came from a Facebook ad", ""]

RULES = ("You are {name}, {life}. Your phone rang, you picked up, and somebody from a company is on the line. {notes}"
         "You tell me what {first} says: one short, casual spoken sentence, at most 18 words, nothing else. You are the customer: "
         "you never speak for the company, never offer, sell or connect anything. {way} ")
LIVES = ["a nurse, 41, just home from a night shift", "a retired teacher, 68, with a dog", "an electrician, 35, between two jobs",
         "a baker with a small shop, 52, up since four", "an accountant, 47, working from home", "a truck driver, 58, on a break",
         "a new parent, 33, with a baby asleep next door", "a hairdresser, 29, between customers",
         "a warehouse supervisor, 44, on lunch", "a landlord, 61, fixing a tap"]
WAYS = ["You use few words.", "You're chatty and drift off a little.", "You're friendly and joke a bit.", "You think out loud: hmm, let me see.",
        "You're direct and want to get to the point.", "You sometimes answer with a question."]
CUT_INS = ["Sorry, hang on. What does that cost?", "Wait, wait. Who did you say you're with?", "Okay, but how long does that take?"]
PERSONAS = {
    "keen": (6, "You did ask for this and you're genuinely interested. Answer the questions they ask with believable details. "
                "After two or three answers ask what the next step is. If they offer to connect you with a specialist, say yes."),
    "sceptic": (4, "You're cautious. Ask who they are and how they got your number, then what it costs. If their answers are reasonable, "
                   "warm up, and if they then offer a specialist, agree to it."),
    "refuses": (3, "You're not interested. Say so politely, and if they push again, say no more firmly and say goodbye."),
    "busy": (3, "You're in the middle of something. Say so and ask them to call you back tomorrow, at a time you name. When they confirm it, say goodbye."),
    "dnc": (1, "You're annoyed. Say: please stop calling me and take me off your list. Then say goodbye."),
    "voicemail": (2, ""),
    "no_answer": (2, ""),
    "busy_line": (1, ""),
}
# Voices the agents don't have, so the two sides never sound like the same person.
HIGH_VOICES = ["Harper", "Marlowe", "Brooklyn", "Imogen", "Lottie", "Pippa", "Tilly", "Bryony"]
LOW_VOICES = ["Russell", "Preston", "Micah", "Sterling", "Hugh", "Edwin", "Toby", "Reuben"]
if config.PROFILE_3090:
    HIGH_VOICES = ["Delia", "Everly", "Freya", "Hadley", "Maeve", "Zoey"]
    LOW_VOICES = ["Alfie", "Easton", "Miles", "Spencer", "Teddy"]
VOICEMAIL = "Hi, you've reached my voicemail. I can't take your call right now, so please leave a message after the tone."


def make_leads(n):
    seen, out = set(), []
    while len(out) < n:
        name = f"{random.choice(FIRST)} {random.choice(LAST)}"
        if name in seen and len(seen) < len(FIRST) * len(LAST):
            continue
        seen.add(name)
        # 555-01xx numbers are reserved for fiction, so these can never reach a real person.
        out.append({"name": name, "phone": f"+1{random.randint(201, 989)}55501{random.randint(0, 99):02d}",
                    "notes": random.choice(NOTES), "list": "Practice", "practice": 1})
    return out


class PracticeCustomer:
    """Plays the customer. To the call it looks like any other phone line."""
    rate = 24000

    def __init__(self, voice, llm, lead, persona=None):
        self.voice, self.llm = voice, llm
        self.persona = persona or random.choices(list(PERSONAS), [p[0] for p in PERSONAS.values()])[0]
        self.person = random.choice(HIGH_VOICES if lead["name"].split()[0] in HIGH else LOW_VOICES)
        self.down = StreamResampler(24000, 16000)
        self.closed = False
        self.session = None
        self.speech = np.zeros(0, np.float32)       # audio waiting to be "spoken" into the line
        self.one_mouth = asyncio.Lock()
        self.heard = []             # what the agent said since our last reply
        self.last_heard = 0.0
        self.agent_talking = False
        self.upto = -1              # the last line of theirs we have dealt with
        self.replies = 0
        self.cuts_in = random.choice([0, 0, 2, 3]) if self.persona in ("keen", "sceptic") else 0    # interrupts them once, after this many replies
        self.slot = random.choice(config.SLOTS_PRACTICE)
        about = f"The company's note about you: {lead['notes']}. " if lead.get("notes") else ""
        self.history = [{"role": "system", "content": RULES.format(name=lead["name"], first=lead["name"].split()[0], life=random.choice(LIVES),
                                                                   notes=about, way=random.choice(WAYS)) + PERSONAS[self.persona][1]}]
        self.wake = asyncio.Event()

    async def send_audio(self, pcm):
        pass

    async def clear(self):
        pass

    async def hangup(self):
        self.closed = True

    async def on_event(self, d):
        if d["type"] == "state":
            self.agent_talking = d["state"] in ("speaking", "thinking")
            self.wake.set()
        elif d["type"] == "line" and d["role"] in ("agent", "human") and d["n"] > self.upto:
            if d["role"] == "human":
                self.agent_talking = False
            self.heard = [h for h in self.heard if h[0] != d["n"]] + [(d["n"], d["text"])]
            self.last_heard = time.monotonic()
            self.wake.set()

    async def _speak(self, text):
        async with self.one_mouth:
            async for x in self.voice.clear(text, self.person):
                self.speech = np.concatenate([self.speech, self.down(x) * 0.8])
            while len(self.speech) and not self.closed:
                await asyncio.sleep(0.05)

    async def _line(self):
        """A real line is never silent: stream continuous 32 ms frames with a little room noise."""
        t0, k = time.monotonic(), 0
        while not self.closed and not self.session.ended:
            part, self.speech = self.speech[:512], self.speech[512:]
            frame = np.random.randn(512).astype(np.float32) * 0.0015
            frame[: len(part)] += part
            self.session.feed(frame)
            k += 1
            await asyncio.sleep(max(0.0, t0 + k * 0.032 - time.monotonic()))

    async def _nods(self):
        """While the agent talks for a while, say "mm-hmm" now and then, as people do, and maybe interrupt once."""
        since = None
        while not self.closed:
            await asyncio.sleep(0.2)
            talking = self.session.state == "speaking"
            since = (since or time.monotonic()) if talking else None
            if since and time.monotonic() - since > 1.5 and self.heard and self.cuts_in and self.replies >= self.cuts_in and not len(self.speech):
                self.cuts_in = 0
                await self._say(random.choice(CUT_INS))
            if since and time.monotonic() - since > 3.5 and not len(self.speech):
                since = time.monotonic() + 4
                if random.random() < 0.5 and self.session.mode == "ai":
                    await self._speak(random.choice(["Mm-hmm.", "Uh-huh.", "Right.", "Okay."]))

    async def _say(self, text=""):
        """Answer what they said (or say `text`)."""
        heard = " ".join(t for _, t in sorted(self.heard))
        self.upto = max(n for n, _ in self.heard)
        self.heard = []
        self.history.append({"role": "user", "content": f'They say: "{heard}"'})
        if not text:
            async for d in self.llm.stream(self.history[:1] + self.history[1:][-12:], slot=self.slot, max_tokens=60, temperature=0.8, patience=1):
                text += d
        text = split_tags(text)[0].strip('" \n') or "Sorry, what was that?"
        self.history.append({"role": "assistant", "content": text})
        self.replies += 1
        await self._speak(text)
        return text

    async def run(self, session):
        """Live through one call; returns when either side hangs up."""
        self.session = session
        line, nods = asyncio.create_task(self._line()), asyncio.create_task(self._nods())
        try:
            await asyncio.sleep(random.uniform(0.3, 0.8))
            if self.persona == "voicemail":
                await self._speak(VOICEMAIL)
                self.speech = np.sin(np.arange(6400) * 2 * np.pi * 1000 / 16000).astype(np.float32) * 0.2     # the beep
                await asyncio.sleep(15)
                return
            await self._speak(random.choice(["Hello?", "Hello?", "Yeah, hello?", "Hi, who's this?"]))
            while not self.closed and not session.ended:
                try:
                    await asyncio.wait_for(self.wake.wait(), 1.0)
                except asyncio.TimeoutError:
                    pass
                self.wake.clear()
                quiet = 1.0 if session.mode == "bridged" else 0.5
                if not self.heard or self.agent_talking or session.mode in ("holding", "connecting") or time.monotonic() - self.last_heard < quiet:
                    await asyncio.sleep(0.1)
                    if self.heard:
                        self.wake.set()
                    continue
                await asyncio.sleep(random.uniform(0.2, 0.7))
                said = await self._say()
                low = said.lower()
                if self.replies >= 2 and ("bye" in low or self.replies >= 14) and session.mode != "bridged":
                    await asyncio.sleep(6)       # give the agent time to say goodbye first
                    if not session.ended and not self.heard:
                        return
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[practice] customer failed: {e!r}", flush=True)
        finally:
            self.closed = True
            line.cancel()
            nods.cancel()
