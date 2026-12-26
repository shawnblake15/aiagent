"""One live conversation: listen, notice when it's our turn, think, speak, and be interruptible all the way.

How an answer gets out quickly, from the caller's last word:
  0.1 s   a pause: read what they said and judge how finished it sounds (both on the processor, ~0.1 s)
  0.2 s   the model starts on an answer, even if we aren't sure they're done; if they go on, it is thrown away unheard
  0.3 s   if nothing is ready yet, sometimes a breath, the way people show they're about to speak
  ~0.5 s  the first clause is spoken while the rest is still being written

An answer goes through three stages. As a draft it can be thrown away at any time. Once it is our turn it is pending: if
they go on talking before its first word is heard, it is withdrawn and we answer everything they said together. Then it is
being spoken, silent gaps between its sentences included: from there on only a real interruption stops it.

A call moves through these modes:
  ai          the agent is talking with the customer
  holding     the customer agreed to a handover; the retention desk is ringing, the agent keeps them company
  connecting  a specialist picked up; the agent introduces them
  bridged     a person talks with the customer; we pass the audio on and keep writing it down
"""
import asyncio
import contextlib
import datetime as dt
import itertools
import random
import re
import time
from collections import Counter, deque

import numpy as np

from . import config, delivery, memory
from .coach import advise, answer_to_offer, asks_to_wait, clear_yes, offered, requested_speed, steer, wants_person
from .ear import Ear, Listener, words
from .honesty import DONT_KNOW, NO_PROMISE, about_itself, asks_if_ai, claims_human, facts, honest_again, honest_line, impossible, introduces_itself, made_up, promises, tidy
from .llm import AI_NOTE, HOLD_NOTE, ContextFull, build_system_prompt, greeting_text
from .mouth import SR, Mouth, Speech
from .resample import StreamResampler
from .voice import pack

GREETING_WAIT_S = 1.6          # outbound call: wait for "hello?", else speak first
HEAD_START_S = 0.7             # how long before our turn the answer is started
COVER_S = 0.28                 # nothing to say yet at this point: maybe a breath
STALL_S = 1.6                  # still nothing: "um..."
IDLE_S = 8.0                   # silence before "are you still there?"
IDLE_YES_NO_S = 5.5            # the same after a question that takes only a yes or a no
UNCLEAR_S = 2.0                # the same after a sound we couldn't make out: "sorry, was that a yes?"
WAIT_S = 30.0                  # the same after "hold on a second"
GOODBYE_S = 1.3                # after our goodbye, leave them time for theirs
ENOUGH_WORDS = 24              # stop at a complete thought, with room for a callback or a question

BACKCHANNEL = {
    "yeah", "yes", "yep", "yup", "uh", "huh", "uh-huh", "mm", "mhm", "mm-hmm", "mm-hm", "hmm", "hm", "okay", "ok", "right",
    "sure", "cool", "alright", "oh", "ah", "wow", "nice", "true", "exactly", "totally", "gotcha", "i", "see",
    "got", "it", "great", "perfect", "all", "uhhuh", "mmhmm", "mmhm", "good", "fair", "enough", "makes", "sense", "thanks", "thank",
    "please",
}
STILL_THERE = {"hello", "hi", "hey", "are", "you", "there", "still"}        # said into a silence, or as we start talking
ITS_ME = {"speaking", "this", "that", "is", "it's", "that's", "he", "she", "him", "her", "me", "am", "i'm", "um"}
_STOP = re.compile(r"\b(?:stop|wait|hold on|hang on|excuse me|no|nope|listen|sorry|one (?:sec|second|moment)|let me)\b", re.I)
_SENT_END = re.compile(r"[.!?\u2026]+[\"')\]]*\s")
_ABBREV = re.compile(r"\b(?:mr|mrs|ms|dr|prof|sr|jr|st|ext|apt|ste|ref|approx|[ap]\.m|i\.e|e\.g|(?:[a-z]\.)+[a-z])\.$", re.I)
_CLAUSE = re.compile(r"[,;:\u2014\u2013]\s|\s-\s")
_TAG = re.compile(r"\[\s*(END|TRANSFER|CANCEL)[^\]]*\]?", re.I)
_BRACKET = re.compile(r"\[[^\]]*\]?")
# The agent announced a handover: whether it wrote the tag or not, what the customer heard is what counts.
_PROMISED = re.compile(r"\b(?:i'll|i will|i'm|i am|let me)\s+(?:just\s+|now\s+|go\s+|going to\s+)?(?:connect(?:ing)?|transfer(?:ring)?|put(?:ting)?|get(?:ting)?|grab(?:bing)?|bring(?:ing)?)\s+"
                       r"(?:you\s+(?:now|through|over|right|to|with)|(?:you\s+)?(?:them|him|her|someone|somebody|one of (?:our|my|the) (?:\w+ )?\w+|(?:an?|our|the|that|your) (?:\w+ )?(?:specialist|agent|expert|colleague|advis[oe]r|person|human))\b"
                       r"(?! (?:\w+ )?(?:to )?(?:call|ring|give|reach|follow|get back|e-?mail|text)))|\bstay on the line\b", re.I)
# One lone word while we're telling them something is hardly ever a turn: "Mm-hmm" came out of the transcriber as "Meal.",
# "Um." or "Man.". These are the ones worth stopping for.
_LONE = {"what", "who", "whose", "why", "how", "when", "where", "which", "busy", "driving", "bye", "goodbye", "cancel", "wrong", "enough", "expensive", "price",
         "help", "robot", "scam", "spam", "pardon", "sorry", "hello", "nevermind", "never", "pass", "louder", "speak", "repeat", "unsubscribe", "remove"}
# The agent said it itself, so it has to be true from now on.
_WONT_CALL = re.compile(r"\b(?:won't|not|never|nobody will|no one will)\b[^.?!]{0,30}\b(?:call|bother|contact)\w*\b[^.?!]{0,14}\b(?:again|anymore|any more)\b(?! (?:today|until|before|this))|"
                        r"\boff (?:our|the|my) (?:call(?:ing)? )?list\b", re.I)
_MACHINE_SAYS = re.compile(r"\b(?:after|at) the (?:tone|beep)\b|\bvoice ?mail ?box\b|\bmail ?box (?:is (?:currently )?full\b(?! of)|has(?:n't| not) been|belongs)|\bautomat(?:ic|ed) voice\b|\bvoice ?mail (?:of|for|system|service|box)\b|\b(?:reached|forwarded to|this is) (?:the |my |our |\w+'s )?voice ?mail\b|"
                           r"\b(?:(?:person|number|party|customer|subscriber) (?:that )?you(?!(?:'re| are) (?:looking|asking))[\w' ]*|(?:the|this|your) (?:\w+ )?(?:number|party|customer|subscriber)) (?:is|are|has been) (?:currently |temporarily )?(?:not available|unavailable|(?:not|no longer) in service|disconnected)\b", re.I)
_DEAD_NUMBER = re.compile(r"\b(?:not|no longer) in service\b|\bhas been disconnected\b|\bnot a (?:valid|working) number\b|\bcheck the number\b", re.I)
_VOICEMAIL = re.compile(r"(?<!you )(?<!you can )(?<!you could )(?<!want to )(?<!like to )\b(?:leave|record) (?:me |us )?(?:a|your) (?:[\w,]+ ){0,6}?(?:message|number)\b(?! (?:with|for) (?:me|him|her|them))|\byou(?:'ve| have) reached\b(?! (?:the |a )?wrong)|"
                        r"\b(?:i|we) can(?:'t|not) (?:take your call|(?:come|get) to the phone\b(?! (?:much|often|during|before|after|until|when)))", re.I)
# Did they ask to be left alone, in whatever words? Only then may the agent say they are off the list.
_LEAVE_ME = re.compile(r"\b(?:stop|quit|don't|do not|never|no more|enough|lose|delete|remove)\b(?:(?!\b(?:the|this|a|an|that|your|of)\b (?:\w+ )?(?:call|phone|ring|contact|number))[^.?!]){0,30}?\b(?:call\w*|phon\w*|ring\w*|contact\w*|bother\w*|number|list)\b|"
                       r"\btake (?:me|my|us|this)\b[^.?!]{0,20}\b(?:off|out)\b|\bleave (?:me|us)\b[^.?!]{0,12}\balone\b|\b(?:harass\w*|unsubscribe|report you)\b", re.I)
_SAY_AGAIN = re.compile(r"^\W*(?:(?:i'm |oh |uh )*sorry|what|pardon|huh|excuse me|come again)\W*$|\b(?:repeat|say (?:(?:that|it) )?again|one more time|what was that|what did you (?:just )?(?:say|ask)|didn't (?:catch|hear|get) (?:that|you|it)|can't hear|breaking up)\b", re.I)
_PRETENDS = re.compile(r"\b(?:the|a|an|our|my) (?:\w+ )?(?:specialist|agent|expert|colleague)(?:'s| is| will)\b[^.?!]{0,16}\b(?:back|coming|here|on (?:the|their|his|her) (?:way|line)|with you|ready)\b|"
                        r"\bwait for (?:an?|the|our|one of our) (?:\w+ )?(?:specialist|agent|expert|colleague)s?\b(?![^.?!]*\bor\b)", re.I)
_TAG_QUESTION = re.compile(r"(?:^|[,.] ?)(?:right|okay|ok|you know|huh|yeah|all right|alright|though)\?\W*$", re.I)
# Said by a person in a conversation these mean nothing; as somebody's long first words, before we spoke, it's a machine.
_MACHINE = re.compile(r"\b(?:get back to you|return your call|call you back|(?:not|n't|unable to|away|out of) [\w ]*(?:phone|home|here|office|answer|available|call)|"
                      r"leave (?:me |us )?(?:your|a) |press (?:one|two|\d)|office hours|currently closed)", re.I)
_TO_ME = r"(?: me| us| here| back| this number| my \w+| at (?:this|my) (?:number|phone|house|home|work)| ever)*"
_NO_MORE = r"(?: again| anymore| any more|\W*$|[.!?,])"
_DNC = re.compile("|".join((
    r"\b(?:do[- ]?not|don't|no)[- ]call (?:list|registry|register)\b", r"\bun-?subscribe\b|\bopt (?:me )?out\b", r"\bleave (?:me|us) (?:the \w+ )?alone\b",
    r"\b(?<!did you )(?<!why you )(?:stop|quit) (?:calling|contacting|phoning|ringing|bothering|harassing|messaging)\b(?! (?:it|that|them|him|her)\b)",
    r"\bstop (?:with )?(?:these|those|the|all|your|making)(?: \w+){0,2} calls?\b", r"\bno more (?:phone |sales )?calls?\b",
    r"\b(?:don't|do not|never)(?: you)?(?: ever| dare)? (?:call|phone|ring|contact|bother|dial)" + _TO_ME + _NO_MORE,
    r"\b(?:don't|do not) want (?:you (?:guys |people |all )?(?:to )?(?:call|phone|contact|ring)(?:ing)?" + _TO_ME + _NO_MORE + r"|(?:any|these|your|more)(?: more| other)* (?:phone |sales )?calls?\b|to be (?:called|contacted)" + _NO_MORE + ")",
    r"\b(?:asked|told) (?:you|them)(?: \w+){0,2} (?:not to|to stop|to quit|never to) (?:call|contact|phone|ring)",
    r"\btake (?:me|us)(?: \w+){0,2} off\b(?! (?:speaker|hold|mute))", r"\b(?:take|get|scratch) (?:my|our|this) (?:name|number|phone|info\w*|details)\b[^.?!]{0,12}\b(?:off|out)\b",
    r"\b(?:remove|delete|lose|erase|forget) (?:me|us|(?:my|our|this) (?:name|number|phone|info\w*|details))\b", r"\bi(?:'ll|'m going to|'m gonna| will) (?:report|sue) (?:you|this)\b",
)), re.I)
_BYE = re.compile(r"\b(?:bye|goodbye|take care|have a (?:good|great|nice)|see you|talk soon|cheers|thanks?|thank you|you too)\b", re.I)
_YES_NO = re.compile(r"(?:^|[.!?,]\s+)(?:(?:so|and|okay|ok|well|um|uh|but|now|then|oh|right|mm)\W+)*(?:do|does|did|are|is|was|were|have|has|can|could|would|will|should|shall|want|need|sounds?|ready|mind|interested|"
                     r"isn't|aren't|don't|didn't)\b(?:(?!\bor\b)[^.?!])*\?\W*$|\b(?:right|okay|ok|yeah|correct|all right)\?\W*$", re.I)
_GOODBYE = re.compile(r"\b(?:good ?)?bye(?: now| then|[, ]+\w+)?\W*$", re.I)         # the last word, whether the model wrote [END] or not
_SPELL = re.compile(r"\b(?:number|e-?mail|address|zip|post ?code|spell|date of birth|account)\b[^?]*\?\s*$", re.I)
_STOCK = re.compile(r"(got it|gotcha|perfect|absolutely|i understand|great|okay,? great|no (?:problem|worries)(?: at all)?|sounds good|awesome|of course|fair enough|(?:oh|ah),? (?:i see|okay))(?=[.,!])", re.I)
_CORRECTING = re.compile(r"\b(?:actually|i meant|make that|i just checked|sorry,? it['’]s|correction|scratch that)\b", re.I)
_DETAIL = re.compile(r"\b(?:(?:i|we) (?:own|rent|pay|spend|have|need|prefer|want)|(?:my|our) (?:bill|budget|plan|policy|address))\b", re.I)
_HESITATION = re.compile(r"\b(?:um+|uh+|hmm+)\b(?![- ]huh)", re.I)
_THINKING = re.compile(r"(?:that depends|it depends|i(?:'m| am) not sure|i think|let me think|i suppose)\b", re.I)
# Small local models occasionally narrate the instructions on a retry.
_NARRATION = re.compile(
    r"^(?:my (?:next )?(?:task|instruction|goal) is|the (?:user|caller|customer) (?:just )?(?:said|asked|wants|has told me)"
    r"|i (?:need to|should|must|will) (?:ask (?:the (?:user|caller|customer)|the question again)"
    r"|(?:find out|determine|check|confirm) (?:if|whether) they\b|respond (?:by|to the user)|follow the (?:script|instructions)))\b", re.I)
_UPSET = re.compile(r"\b(?:upset|angry|mad|annoy\w*|frustrat\w*|unhappy|disappoint\w*|complain\w*|furious|ridiculous|terrible|sick of|fed up|already told)\b", re.I)

# "Why don't you call me back?", "You guys never call back.", "Did you lose my number?": the opposite of a refusal.
_CALL_US = re.compile(r"\bwhy (?:don't|do not) (?:you|they) (?:just )?(?:call|phone|ring|contact)\b|(?<!it )\bif (?:you|they|you guys) (?:don't|do not|never) (?:call|phone|ring|contact)\b(?![^.?!,]*\b(?:again|any ?more)\b)|"
                      r"(?<!told )\b(?:they|you|guys|people|nobody) never (?:call|phone|ring|contact)\w*\b(?![^.?!,]*\b(?:again|any ?more)\b)|\bdid(?:n't)? you (?:guys )?(?:just |already )?(?:lose|forget)\b|"
                      r"\b(?:don't|do not) (?:take|remove|delete|lose|erase|forget) (?:me|us|my|our)\b", re.I)

DNC_LINE = "Sorry about that. I've taken you off our list, so you won't hear from us again. Take care, bye."
GETTING_ONE = ("Okay, stay on the line, I'm getting one now.", "Great, hang on, I'll get them for you.", "Sure, one moment, I'll get someone on the line.",
               "All right, stay with me, I'm getting a specialist now.")
MAY_I = ("Want me to get a specialist on the line for you?", "Should I get you a specialist? It only takes a moment.", "I can get a specialist on the line, would that be all right?")
A_YES = "Sorry, was that a yes?"
# When everything it can think of was said before, the talk goes in circles: offer a way on, then let them go.
STUCK = ("That's more than I know, honestly. Should I get somebody on the line who does?", "I really can't tell you more than that, sorry. Should somebody call you about it another day?",
         "I don't want to keep you any longer, then. Thanks for your time. Bye.")
TAKE_YOUR_TIME = ("Sure, take your time.", "Yeah, no rush.", "Of course, I'll wait.")
MAY_I_GO_ON = " Is it okay if I ask you two quick things?"
UNSAID = "They cut you off. You still wanted to say this, so work it in: "


def is_backchannel(text):
    w = words(text)
    return not w or (len(w) <= 4 and all(x in BACKCHANNEL for x in w))


def wants_no_calls(text):
    return bool(_DNC.search(_CALL_US.sub(" ", text.replace("\u2019", "'"))))


def sounds_like_voicemail(text, first_words=False):
    text = text.replace("\u2019", "'")
    if _MACHINE_SAYS.search(text):
        return True                                    # a machine doesn't ask: "Do you want to leave a message for her?"
    return "?" not in text and bool(_VOICEMAIL.search(text) or first_words and len(words(text)) >= 9 and _MACHINE.search(text))


def is_echo(text, ours):
    """Our own voice coming back from their loudspeaker."""
    w, o = words(text), " ".join(words(ours))
    if len(w) < 3:
        return False
    pairs = [f"{a} {b}" for a, b in zip(w, w[1:])]
    return sum(p in o for p in pairs) >= 0.7 * len(pairs)


def split_tags(text):
    """(what to say, {tags}) for a piece of model output."""
    tags = {m.group(1).upper() for m in _TAG.finditer(text)}
    return re.sub(r"\s+", " ", _BRACKET.sub(" ", text)).strip(), tags


def sentence_ends(text):
    """Boundaries shared by the streaming writer and fixed lines, including names like Dr. J. Reed."""
    for m in _SENT_END.finditer(text):
        if text[m.start()] == ".":
            before = text[:m.start() + 1]
            if _ABBREV.search(before) or re.search(r"\b[A-Z]\.$", before):
                continue
        yield m.end()


def find_cut(buf, first):
    """Where to cut the answer that is being written into a piece to say. The first piece is cut early, for speed."""
    open_tag = buf.rfind("[")
    if open_tag > buf.rfind("]"):          # never cut in the middle of a [TAG]
        buf = buf[:open_tag]
    end = next(sentence_ends(buf), None)
    if end:
        return end
    n = len(buf.split())
    if first or n > 22:
        for m in _CLAUSE.finditer(buf):
            if len(buf[:m.end()].split()) >= (3 if first else 6):
                return m.end()
    return None


class Recorder:
    """Both sides on one timeline, written to disk while the call goes on: customer left, us right."""
    RATE = 16000

    def __init__(self, path):
        import soundfile as sf
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.f = sf.SoundFile(path, "w", self.RATE, 2, format="MP3")
        self.t0 = time.monotonic()
        self.sides = ([], [])
        self.have = [0, 0]             # samples per side, counted from the start
        self.hole = [None, None]       # the last silence we filled in, while it can still be taken out again
        self.written = 0

    def add(self, side, x):
        """16 kHz float32 that was just heard."""
        if not self.f:
            return
        gap = int((time.monotonic() - self.t0) * self.RATE) - len(x) - self.have[side]
        if gap > self.RATE // 4:                       # a real hole, not network jitter
            self.hole[side] = np.zeros(gap, np.float32)
            self.sides[side].append(self.hole[side])
            self.have[side] += gap
        elif gap < -self.RATE // 4 and self.hole[side] is not None:       # it only came late: put it where it belongs
            h = self.hole[side]
            i = next((i for i, y in enumerate(self.sides[side]) if y is h), None)
            if i is not None:
                k = min(-gap, len(h))
                self.hole[side] = self.sides[side][i] = h[k:]
                self.have[side] -= k
        self.sides[side].append(x)
        self.have[side] += len(x)
        if min(self.have) - self.written > 4 * self.RATE or max(self.have) - self.written > 8 * self.RATE:
            self._write(max(min(self.have), max(self.have) - 2 * self.RATE))

    def _write(self, upto):
        n = upto - self.written
        out = np.zeros((n, 2), np.float32)
        for s in (0, 1):
            x = np.concatenate(self.sides[s]) if self.sides[s] else out[:0, 0]
            out[:len(x[:n]), s] = x[:n]
            self.sides[s][:] = [x[n:]]
            self.have[s] = max(self.have[s], upto)
        self.f.write(out)
        self.written = upto

    def close(self):
        if self.f:
            if max(self.have) > self.written:
                self._write(max(self.have))
            self.f.close()
            self.f = None


class Reply:
    """An answer in the making. It is prepared while we wait to see if the caller is done, and only then heard."""
    ids = itertools.count(1)

    def __init__(self, user, quiet_at):
        self.id = next(self.ids)
        self.user, self.quiet_at = user, quiet_at      # what it answers, and when they stopped talking
        self.take([])
        self.speeches = []
        self.approved = asyncio.Event()
        self.text = ""                                 # everything the model wrote
        self.tags = set()
        self.asked_ai = False                          # it had to say what it is
        self.offer = None                              # their answer, if we had just offered a specialist: yes, no, later, or "" (unclear)
        self.transfer_pending = False                  # permission belongs to this reply until its announcement is heard
        self.coach = None                              # (what this is about, advice for the model)
        self.again = None                              # why the model has to write the next sentence again
        self.fixed = False                             # something in it was replaced
        self.ready = False                             # the one right answer, without the model
        self.hesitates = False                         # there is an "um" in it
        self.speed = None                              # only committed once this turn is approved
        self.previous_speed = None
        self.level = self.previous_level = None
        self.rhythm = 1.0                 # this turn only, from the incoming audio
        self.history_at = None                         # index of our answer, even if the caller speaks over it
        self.line_start = 0                            # first speech on the current transcript line
        self.m = {}
        self.task = None
        self.began = None                              # when its first word left
        self.open = True                               # more of it may still be on its way
        self.must = False                              # a fixed line: what they don't let us say, the model works in later

    def take(self, notes):
        """The private notes it takes into account."""
        self.notes = list(notes)
        self.content = "\n\n".join([self.user, *(f"[Note: {n}]" for n in notes)])

    def remember(self, history):
        self.history_at = len(history)
        history.append({"role": "assistant", "content": self.text.strip()})

    def asked(self):
        """The question it ends on has been heard, so whatever they say now is an answer."""
        i = self.text.rfind("?")
        return i >= 0 and len(" ".join(s.heard_words() for s in self.speeches if s.text and s.started)) >= i


class CallSession:
    def __init__(self, ears, voice, llm, agent, settings, lead, transport, hooks, slot=-1, recording=None, phone=False, desk=True):
        """hooks: on_event(session, dict), on_transfer(session, source), on_stay(session), on_no_calls(session), on_end(session)
        desk: a specialist could take a call right now, so the agent may offer one."""
        self.ears, self.voice, self.llm, self.agent, self.lead, self.tx, self.hooks = ears, voice, llm, agent, lead or {}, transport, hooks
        self.slot, self.settings, self.desk = slot, settings, desk
        self.style = agent.get("style") or {}
        self.voice_name, self.speed = agent.get("voice"), agent.get("speed") or 1.0
        self.level = 0                    # caller's volume preference, in 3 dB steps
        self.disclose = settings.get("disclose_ai", True) and phone
        self.max_call_s = settings["max_call_min"] * 60
        self.history = [{"role": "system", "content": build_system_prompt(agent, settings, lead, desk)}]
        self.transcript = []
        self.metrics = []
        self.flags = set()             # facts we know for certain: voicemail, message_left, dead_number, do_not_call
        self.started = time.time()
        self.t0 = time.monotonic()
        self.mode, self.state = "ai", ""
        self.ended, self.end_reason = False, ""
        self.rec = Recorder(recording) if recording else None
        self.down = StreamResampler(SR, 16000)
        self.taps = set()              # people listening in: called with (side, 16 kHz float32)
        self.levels = [0.0, 0.0]       # loudest moment since the dashboard last looked: customer, us

        self.ear = Ear(ears, self, tempo=float(self.style.get("tempo", 1)), murmurs=float(self.style.get("murmurs", 1)))
        self.mouth = Mouth(transport, self.style.get("room", "none"), self._line_starts, self._we_were_heard)
        self.draft = None              # an answer nobody has heard yet
        self.reply = None              # the answer being spoken
        self.greeting = None
        self.greet_pending = True
        self.notes = []                # private notes for the agent, delivered with the caller's next words
        self.cut_off = None            # (what was left to say, when, had our question been heard) if they just interrupted us
        self.carried = ""              # what they said before they went on: the answer to it was withdrawn
        self.covered = self.hesitated = False
        self.openers = []              # stock phrases used at the start of answers
        self.honest = self.unknown = self.stuck = 0
        given = [agent.get(k) for k in ("instructions", "knowledge", "first_message")] + [settings.get("rules")] + list(self.lead.values())
        self.told = " . ".join(str(x) for x in given if x)
        day = dt.date.today()
        dates = f"{day:%A %B} {day + dt.timedelta(days=1):%A %B} {day + dt.timedelta(days=30):%B}"
        self.known = facts(self.told) | facts(dates)   # every number and day the agent may repeat
        self.seen = Counter()          # how often a situation the coach knows came up
        self.offers = 0
        self.wrong_number = False      # they said they aren't the one we're looking for
        self.waiting = False           # they asked us to hold on
        self.ending = False            # we said goodbye; they may still have something to say
        self.closing = False           # nothing they say changes that this call ends (do not call, voicemail)
        self.transfer_wanted = False
        self.wrapping_up = False
        self.last_activity = time.monotonic()
        self.unclear = 0.0             # when they last made a sound we couldn't make out
        self.nudges = 0
        self.recent_clip = {}

        self.rep_tx, self.rep_name, self.rep_feed = None, "", None
        self.rep_listener = self.cust_listener = None
        self.tasks = set()

    # ------------------------------------------------------------------ lifecycle
    def _spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)

        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception():
                print(f"[call] {t.exception()!r}", flush=True)
        t.add_done_callback(done)
        return t

    def event(self, data):
        self.hooks.on_event(self, data)

    def _state(self, state):
        if state != self.state:
            self.state = state
            self.event({"type": "state", "state": state})

    async def start(self):
        self._spawn(self.mouth.run())
        self._spawn(self.llm.warm(self.history[:1], self.slot))
        self.greeting = Reply("", time.monotonic())
        self.greeting.text = greeting_text(self.agent, self.lead, self.settings, self.disclose)
        self.greeting.must = True
        self.greeting.task = self._spawn(self._say_pieces(self.greeting, self._cut_up(self.greeting.text, greeting=True)))
        self._state("listening")
        self._spawn(self._greeting_timer())
        self._spawn(self._watch())

    async def stop(self, reason="hangup"):
        if self.ended:
            return
        self.ended, self.end_reason = True, reason
        me = asyncio.current_task()
        for t in list(self.tasks):
            if t is not me:
                t.cancel()
        # Someone who says "take me off your list" and hangs up has still told us.
        last = await self.ear.last_words() if self.mode != "bridged" else ""
        self.ear.close()
        if words(last):
            self.add_line("user", last)
            self._note_refusal(last)
        if self.cust_listener:
            await asyncio.gather(self.cust_listener.finish(), self.rep_listener.finish())
        if self.rec:
            await asyncio.to_thread(self.rec.close)
        await self.hooks.on_end(self)

    async def hang_up(self, reason):
        """End the call from our side."""
        if self.ended:
            return
        try:
            await self.tx.hangup()
        except Exception as e:
            print(f"[call] hangup failed: {e!r}", flush=True)
        await self.stop(reason)

    async def _watch(self):
        """Nobody should hold a line forever: ask on silence, then hang up; wrap up very long calls."""
        while True:
            await asyncio.sleep(0.1)
            now = time.monotonic()
            speaking = self.speaking
            if self.state == "speaking" and not speaking:
                self._state("listening")
            if self.mode != "ai" or self.transfer_wanted or speaking or self.ear.busy or self.greet_pending or self.ending or self.pending:
                self.last_activity = now
                if self.mode != "ai" or self.transfer_wanted:
                    continue
            if now - self.t0 > self.max_call_s and not self.wrapping_up:
                self.wrapping_up = True
                self.notes.append("This call has run long. Wrap up politely now and agree on a next step.")
            if now - self.t0 > self.max_call_s + 90:
                self.ending = self.closing = True
                return await self._farewell("I'm so sorry, I have to jump off now, but someone will follow up with you. Thanks for your time, bye!", "time limit")
            yes_no, unclear = bool(self.reply and _YES_NO.search(self.reply.text.strip())), self.unclear > self.last_activity and not self.nudges
            if now - self.last_activity > (WAIT_S if self.waiting else UNCLEAR_S if unclear else IDLE_YES_NO_S if yes_no else IDLE_S):
                self.nudges += 1
                self.last_activity = now
                if self.nudges <= 2:
                    await self.say((A_YES if yes_no else "Sorry, I didn't catch that.") if unclear else
                                   "Hello, are you still there?" if self.nudges == 1 else "Sorry, I can't hear you. Can you hear me?", must=False)
                    if self.nudges == 2:
                        self.flags.add("trouble")
                else:
                    await self.say("I can't hear anything on my end, so I'll try you another time. Bye!", must=False)
                    await self._said()
                    if self.nudges > 2 and not self.ear.busy:       # unless they came back just now
                        return await self.hang_up("no response")

    # ------------------------------------------------------------------ audio in and out
    def feed(self, x):
        """16 kHz float32 audio from the customer."""
        if self.ended:
            return
        self.levels[0] = max(self.levels[0], float(np.sqrt((x * x).mean())) if len(x) else 0.0)
        if self.rec:
            self.rec.add(0, x)
        for tap in list(self.taps):
            tap(0, x)
        if self.mode == "bridged":
            self.rep_tx.send_audio((np.clip(x, -1, 1) * 32767).astype(np.int16))
            self.cust_listener.feed(x)
        else:
            self.ear.feed(x)

    def _we_were_heard(self, frame, level):
        """20 ms that the customer has just heard from our side."""
        self.levels[1] = max(self.levels[1], level)
        if self.rec or self.taps:
            x = self.down(frame)
            if self.rec:
                self.rec.add(1, x)
            for tap in list(self.taps):
                tap(1, x)

    def take_levels(self):
        out, self.levels = self.levels, [0.0, 0.0]
        return out

    @property
    def speaking(self):
        """We have the floor. A silent gap between two sentences of the same answer counts too, a breath before it doesn't."""
        r = self.reply
        return bool(r and r.began and (r.open or self.mouth.busy))

    @property
    def expecting(self):
        """We've said our part and wait for theirs."""
        r = self.reply
        return self.mode == "ai" and bool(r and r.began) and not (self.speaking or self.pending or self.draft or self.greet_pending or self.ending or self.closing)

    @property
    def pending(self):
        """It is our turn, but they haven't heard anything yet."""
        r = self.reply
        return bool(r and not r.began and (r.open or self.mouth.queue))

    # ------------------------------------------------------------------ what we hear (called by Ear)
    def _let_them_talk(self):
        """What we haven't started saying waits. In the middle of an answer only briefly: if they really want to say
        something, we will have stopped by then, and a TV in the background shouldn't hold us up."""
        self.mouth.wait = time.monotonic() + (1.5 if self.speaking else 60)

    def heard_start(self):
        self._let_them_talk()
        if not self.speaking:
            self._state("hearing")

    def heard_so_far(self, text):
        self.event({"type": "partial", "text": text})
        if self.greet_pending and sounds_like_voicemail(text, True):
            self._machine_answered(text)

    def heard_pause(self, text, at):
        """They stopped, maybe only for a moment. Start on an answer, so it's ready if it really is our turn."""
        if self.mode not in ("ai", "holding") or self.greet_pending or self.ending or self.ear.endless and (self.speaking or self.pending):
            return
        if (self.speaking or self.pending) and self._just_listening(text):
            self.mouth.wait = 0
        elif words(text) and not self.speaking:
            if self.pending:
                self._withdraw()
            text = f"{self.carried} {text}".strip()
            if self.draft:
                if self.draft.user == text:
                    return
                self._drop_draft()
            self.draft = self._answer(text, at - HEAD_START_S)

    def heard_more(self):
        self._let_them_talk()
        self._drop_draft()

    def heard_gap(self):
        """The moment for a "mm-hm"."""
        if self.mode == "ai" and not (self.greet_pending or self.closing or self.pending or self.ending):
            kind = random.choices(("mmhm", "uhhuh", "yeah"), (60, 30, 10))[0]
            clip = self._clip(kind)
            if clip is None:
                kind, clip = "yeah", self._clip("yeah")
            if clip is not None:
                self.mouth.murmur(clip, 0.55)
                self.event({"type": "murmur", "kind": kind})
                return len(clip) / SR
        return 0

    def _just_listening(self, text):
        """A sound that means "go on", or our own voice coming back from their loudspeaker: not a turn. But once our
        question is out, "yeah" is an answer."""
        r, w = self.reply, words(text)
        if not w or is_echo(text, r.text if r else ""):
            return True
        if delivery.volume_request(text) is not None:
            return False
        answers = r and r.began and r.asked() and (r is not self.greeting or r.text.rstrip()[-1:] == "?")      # not to "is this Daniel?"
        if len(w) == 1 and r and r.began and not answers and "?" not in text and not _STOP.search(text) and w[0] not in _LONE:
            return True
        if r is self.greeting and r:                   # "Hey, is this Daniel?" "Yes, this is Daniel." and we go on
            name = set(words(self.lead.get("name") or ""))
            return len(w) <= 8 and all(x in BACKCHANNEL | STILL_THERE | ITS_ME | name for x in w)
        if r and r.began and r.asked():
            return False
        return len(w) <= 8 and all(x in BACKCHANNEL | STILL_THERE for x in w)

    def heard_softly(self, text):
        """A sound too soft to count as talking, while we wait for an answer. Returns whether to take it as their turn."""
        if not text:
            self.unclear = time.monotonic()
            return False
        if offered(self._ours()):                      # nobody is put through because a door squeaked
            self.last_activity = time.monotonic()
            self.add_line("user", text)
            self.history.append({"role": "user", "content": text})
            self._spawn(self.say(A_YES if answer_to_offer(text) == "yes" else "Sorry, was that a no?", must=False))
            return False
        return True

    def _ours(self):
        """What we said last, as far as their answer is concerned: not our "sorry, was that a yes?" """
        lines = [t["text"] for t in self.transcript if t["role"] == "agent"]
        return next((x for x in reversed(lines) if x not in (A_YES, "Sorry, was that a no?")), "")

    def heard_over(self, text, seconds):
        """They talk while we do. True if we stopped for it. The last word may be cut off, so it only counts next time."""
        if self.mode == "connecting" or self.closing or self.ended:
            return False
        r, w = self.reply, words(text)
        if self._just_listening(text):
            return False
        stop = _STOP.search(text) or delivery.volume_request(text) is not None
        if r and r.began and r.user and self.ear.began - r.began < 0.7:
            # We had only just started, so they weren't done yet: give way. Unless it is an echo of our first words.
            if " ".join(w) in " ".join(words(r.text)):
                return False
        elif not stop and (self._just_listening(" ".join(w[:-1])) or len(w) < 3 and seconds < 0.8):
            return False
        self._interrupted()
        return True

    def heard_turn(self, text):
        """They are done. Our turn."""
        self.mouth.wait = 0
        if self.mode == "bridged" or self.ended:
            return
        text, quiet_at = text.strip(), self.ear.quiet_at
        if self.closing or self.mode == "connecting":  # nothing they say changes what happens next
            if words(text):
                self.add_line("user", text)
                self.history.append({"role": "user", "content": text})
                self.known |= facts(text)
                self._note_refusal(text)
            return
        if self.reply and self.reply.transfer_pending:
            # An overlapping "mm-hmm" can finish after the announcement. A new
            # question, hesitation or change of mind must be handled before dialing.
            cue = " ".join(words(text))
            if "?" not in text and cue in ("", "mm-hmm", "mm-hm", "mmhmm", "mhm", "uh-huh", "okay", "ok", "right",
                                           "yes", "yes please", "yeah", "yeah sure", "sure", "all right", "thanks", "thank you"):
                self._drop_draft()
                return
            self.reply.transfer_pending = False
        if self.speaking or self.pending:
            if self.ear.endless:
                return                                 # a TV: it may have been the reason why we waited, but it can't cut us off
            if self._just_listening(text):
                if len(words(text)) > 1 and self.reply is self.greeting:
                    self.add_line("user", text)
                    self.history.append({"role": "user", "content": text})
                return                                 # they let us go on
            self._interrupted()
        elif not words(text) or self.cut_off and not self.cut_off[2] and is_backchannel(text):
            rest, self.cut_off = self.cut_off, None
            self.notes = [n for n in self.notes if not n.startswith(UNSAID)]
            self._drop_draft()
            if rest and time.monotonic() - rest[1] < 6 and words(rest[0]):
                self._spawn(self.say(rest[0]))         # it was nothing: carry on where we were
            elif self.state == "hearing":
                self._state("listening")
            return
        self.cut_off = None
        now = time.monotonic()
        self.last_activity, self.nudges = now, 0
        self.flags.discard("trouble")
        self.known |= facts(text)
        self.add_line("user", text, merge=bool(self.carried))
        text, self.carried = f"{self.carried} {text}".strip(), ""
        if self._note_refusal(text):
            self._drop_draft()
            self.greet_pending = False
            self.ending = self.closing = True
            self._spawn(self._farewell(DNC_LINE, "asked not to be called"))
            return
        if sum(t["role"] == "user" for t in self.transcript) <= 3 and sounds_like_voicemail(text, self.greet_pending):
            self._machine_answered(text)
            return
        if self.greet_pending:
            self.greet_pending = False
            self.history.append({"role": "user", "content": text})
            self._greet(quiet_at)
            return
        if self.ending:
            if is_backchannel(text) or (_BYE.search(text) and "?" not in text):
                self._spawn(self.hang_up("agent ended call"))
                return
            self.ending = False                        # they had something else to say after all
        r, self.draft = self.draft, None
        if not r or r.user != text or not r.ready and r.notes != self.notes:
            if r:
                r.task.cancel()
            r = self._answer(text, 0)
        r.quiet_at = quiet_at
        self._approve(r)

    def _machine_answered(self, text):
        self.flags.add("dead_number" if _DEAD_NUMBER.search(text) else "voicemail")
        self._drop_draft()
        self.greet_pending = False
        self.ending = self.closing = True
        self._spawn(self._voicemail())

    def _note_refusal(self, text):
        if wants_no_calls(text):
            self._no_more_calls()
            return True
        return False

    def _no_more_calls(self):
        if "do_not_call" not in self.flags:
            self.flags.add("do_not_call")
            self.hooks.on_no_calls(self)

    # ------------------------------------------------------------------ answering
    def _drop_draft(self):
        if self.draft:
            self.draft.task.cancel()
            self.draft = None

    def _withdraw(self):
        """They went on before our answer was heard. Forget it, and answer all they said together."""
        r, self.reply = self.reply, None
        self.mouth.cut()
        if r.task:
            r.task.cancel()
        if r.history_at is not None:
            self.history.pop(r.history_at)
        if self.history[-1] == {"role": "user", "content": r.content}:
            self.history.pop()
        self.speed = r.previous_speed or self.speed
        if r.previous_level is not None:
            self.level = r.previous_level
        self.carried = r.user
        self.notes = r.notes + self.notes
        if r.must:
            self.notes.append(UNSAID + r.text)
        self.ending = self.closing                     # a goodbye nobody heard ends nothing
        if self.mode == "ai":
            self.transfer_wanted = False

    def _answer(self, text, start_at):
        r = Reply(text, self.ear.quiet_at)
        r.speed = requested_speed(text, self.speed)
        # Capture timing before Ear resets. Don't infer pace from a fragment or override a chosen speed.
        if self.ear.talking and not self.carried and not self.ear.spelling and r.speed == self.speed == 1:
            r.rhythm = delivery.rhythm(len(words(text)), self.ear.quiet_at - self.ear.began)
        lines, ours = [t["text"] for t in self.transcript if t["role"] == "agent"], self._ours()
        if self.mode == "ai" and self.desk and "do_not_call" not in self.flags:
            r.offer = answer_to_offer(text) if offered(ours) else "yes" if wants_person(text) else None
        line = self._ready_answer(r)
        if line:                                       # private notes wait for the next answer
            r.ready = True
            r.task = self._spawn(self._write_down(r, line))
            return r
        r.take(self.notes)
        if self.mode == "ai" and not self._asks_if_ai(text):
            r.coach = advise(text, self.seen, self.desk) or steer(text, lines, self.desk)
            if r.coach and r.coach[0] == "wrong" and "?" not in text:
                # A small model may promise to forward the call or address the wrong person by name.
                r.ready = True
                r.tags.add("END")
                r.task = self._spawn(self._write_down(r, "Sorry, I have the wrong number. Goodbye."))
                return r
            if r.speed != self.speed and not (r.coach and r.coach[0] in ("wrong", "not_interested", "bye")):
                r.coach = "pace", "The speaking pace has been adjusted. Answer their question or repeat the last point very simply."
            elif _CORRECTING.search(text) and (not r.coach or r.coach[0] == "steer") and not r.offer:
                r.coach = "correction", "They corrected a detail. Acknowledge just the corrected value in a few words. No question or offer."
            elif MAY_I_GO_ON.strip() in ours and answer_to_offer(text) == "yes":
                r.coach = "go_on", "They let you go on. Ask your first question now, only that."
            elif r.offer == "yes":
                r.coach = "yes", "They said yes to the specialist. If they also asked something, answer it in a few words. Then say you're getting the specialist now, and end with [TRANSFER]."
            elif r.offer == "no" and (not r.coach or r.coach[0] in ("not_interested", "steer")):
                r.coach = "no", ("Thank them and say goodbye with [END]." if self.seen["no"] or r.coach and r.coach[0] == "not_interested" else
                                 "They don't want the specialist now, that's fine. Offer once that somebody calls them another day instead. If they're leaving, just say goodbye with [END].")
            elif not r.coach and _DETAIL.search(text):
                r.coach = "detail", "They answered you. Skip the recap and ask ONLY the next missing question or offer the next step. Under fifteen words."
        r.task = self._spawn(self._write(r, start_at))
        return r

    def _asks_if_ai(self, text):
        """Once we have said it, "well, if you're an AI..." isn't a question any more."""
        return asks_if_ai(text) and not (self.honest and "?" not in text)

    def _ready_answer(self, r):
        """Some moments have one right answer. It isn't left to the model, and it is there at once."""
        text = r.user
        if self.mode != "ai":
            return None
        if asks_if_ai(text) and not self.honest and len(words(text)) <= 12 and sum(t["role"] == "agent" for t in self.transcript) <= 3:
            r.asked_ai = True
            return honest_line(random.randrange(4)) + MAY_I_GO_ON
        request = delivery.volume_request(text)
        if request is not None:
            r.level = max(-2, min(2, self.level + request)) if request else 0
            if not request:
                return "Sure, back to normal."
            if self.level == r.level:
                return "That's as loud as I can go." if request > 0 else "That's as quiet as I can go."
            return "Can you hear me better now?" if request > 0 else "Sure, is this better?"
        if asks_to_wait(text):
            r.tags.add("WAIT")
            return random.choice(TAKE_YOUR_TIME)
        if r.offer == "yes" and clear_yes(text):
            r.tags.add("TRANSFER")
            return random.choice(GETTING_ONE)
        return None

    async def _write_down(self, r, line):
        r.text = line
        await self._say_pieces(r, self._cut_up(line))
        await r.approved.wait()
        await self._wrote(r)

    def _approve(self, r):
        """It is our turn: the answer may be heard, as far as it exists."""
        now = time.monotonic()
        r.m.update(turn_ms=round((now - r.quiet_at) * 1000), stt_turn_ms=self.ear.check_ms)
        self.reply = r
        r.previous_speed = self.speed
        self.speed = r.speed or self.speed
        r.previous_level = self.level
        if r.level is not None:
            self.level = r.level
        self.honest += r.asked_ai
        self.waiting = False
        if r.coach:
            self.seen[r.coach[0]] += 1
            self.wrong_number |= r.coach[0] == "wrong"
        self.history.append({"role": "user", "content": r.content})
        self.notes = self.notes[len(r.notes):]
        self._state("thinking")
        r.approved.set()
        for s in r.speeches:
            self.mouth.say(s)
        self._spawn(self._cover(r))

    def _messages(self, r, fix=None, *, budget=None):
        extra = "\n\n" + HOLD_NOTE if self.mode == "holding" else ""
        if r.asked_ai:
            extra += "\n\n" + AI_NOTE.format(line=r.text.strip())
        elif r.coach:
            extra += f"\n\n[Note: {r.coach[1]}]"
        if fix:
            extra += f"\n\n[Note: {fix}]"
        before = self.history
        if r.approved.is_set() and before[-1] == {"role": "user", "content": r.content}:
            before = before[:-1]                         # current question is already in the history
        current = r.content + extra
        if budget is None:
            context = config.call_context(len(getattr(self.hooks, "live", ())))
            fixed = memory.message_cost([before[0], {"role": "user", "content": current}])
            budget = max(500, context - fixed - 192)      # reserve the reply and the model's template
        return memory.conversation(before, current, budget=budget)

    async def _write(self, r, start_at):
        await asyncio.sleep(max(0.0, start_at - time.monotonic()))
        pieces = asyncio.Queue()
        speaker = asyncio.create_task(self._say_pieces(r, pieces))
        try:
            if self._asks_if_ai(r.user):               # never left to the model
                r.asked_ai = True
                line = honest_again(self.honest) if self.honest else honest_line(random.randrange(4))
                r.text = line + " "
                pieces.put_nowait(line)
            await self._think(r, pieces)
            pieces.put_nowait(None)
            await speaker
        finally:
            if not speaker.done():
                speaker.cancel()
        await r.approved.wait()
        await self._wrote(r)

    async def _think(self, r, pieces):
        tries, failed, fix, budget = 1, 0, None, None
        t0, give_up = time.monotonic(), time.monotonic() + 14
        while True:
            buf, got, enough = "", False, False
            messages = self._messages(r, fix, budget=budget)
            if fix and r.text:
                messages.append({"role": "assistant", "content": r.text.strip()})
            try:
                async with contextlib.aclosing(self.llm.stream(messages, slot=self.slot, fresh=failed > 0)) as written:
                    async for delta in written:
                        if "llm_ttft_ms" not in r.m:
                            r.m["llm_ttft_ms"] = round((time.monotonic() - t0) * 1000)
                        got = True
                        buf += delta
                        while not (enough or r.again) and (cut := find_cut(buf, not r.text)) is not None:
                            self._piece(r, buf[:cut], pieces, tries)
                            buf = buf[cut:]
                            enough = self._enough(r)
                        if enough and buf.strip():
                            # A closing [END] sometimes comes one token after the last sentence.
                            # Stop before any extra speech, but let that tag finish arriving.
                            if not buf.lstrip().startswith("["):
                                return
                            if "]" in buf:
                                r.tags.update(split_tags(buf.split("]", 1)[0] + "]")[1])
                                return
                        if r.again:
                            break
                if buf.strip() and not (enough or r.again):
                    self._piece(r, buf, pieces, tries)
                if r.again:                            # it goes on from what was good, and is told what to do instead
                    fix, tries, r.again = r.again, tries + 1, None
                    r.tags.clear()
                    continue
                more = ""
                if self.mode == "ai" and self.desk and "TRANSFER" in r.tags and r.offer in (None, "") and "?" not in r.text:
                    more = self._may_i(r)              # it wants to connect them, but never asked
                elif not words(r.text):
                    more = "Okay. Is there anything you'd like to know?"
                if more:
                    r.text += more + " "
                    pieces.put_nowait(more)
                return
            except asyncio.CancelledError:
                raise
            except ContextFull:
                # A custom model may tokenize very differently. Don't stall for 14 s retrying an identical prompt.
                if got or budget == 0:
                    break
                budget = 512 if budget is None else 0
                continue
            except Exception as e:                     # the model server hiccuped or is being restarted
                print(f"[call] the model did not answer: {e!r}", flush=True)
                failed += 1
                if got:
                    return
                if time.monotonic() > give_up:
                    break
                await asyncio.sleep(0.7)
        if not r.text.strip():
            r.text = "Sorry, I'm having trouble with my line. Could we call you back?"
            pieces.put_nowait(r.text)

    @staticmethod
    def _enough(r):
        """One question is enough for them to answer, and nobody listens to a speech."""
        said = r.text.rstrip()
        last = re.split(r"(?<=[.!?])\s+", said)[-1]
        return said.endswith("?") and len(words(last)) > 3 and not _TAG_QUESTION.search(last) or len(said.split()) >= ENOUGH_WORDS and said[-1:] in ".!?"

    def _piece(self, r, raw, pieces, tries=2):
        """Check one piece of the answer and pass it on to be spoken."""
        text, tags = split_tags(raw)
        r.tags |= tags
        if not words(text) or "ASKED" in r.tags:       # nothing to say, or we just asked something they have to answer first
            return
        if r.asked_ai and about_itself(text):
            return
        if self.honest and introduces_itself(text, self.agent["name"]) and not re.search(r"\bwho\b|\bname\b", r.user, re.I):
            return
        text = tidy(text)
        if len(words(text)) > 1 and " ".join(words(text)) in " ".join(words(r.text)):      # it has just said that
            return
        wrong = self._whats_wrong(r, text)
        if wrong:
            why, instead = wrong
            print(f"[call] kept from the customer: {text!r}", flush=True)
            if tries < 3:
                r.again = why
                return
            if r.fixed or r.text.rstrip()[-1:] in (".", "!", "?"):
                return                                 # it does without this sentence
            text, r.fixed = instead(r) if callable(instead) else instead or self._may_i(r), True
        text = self._hesitate(r, text if r.text else self._vary(text, r.user))
        if not words(text):
            return
        r.text += text + " "
        pieces.put_nowait(text)

    def _whats_wrong(self, r, text):
        """(why, what to say instead) if this may not be said, else None."""
        plain = text.replace("\u2019", "'")
        if _NARRATION.match(plain):
            return "Speak directly to the caller. Give only the words they should hear.", "Sorry, could you say that again?"
        if claims_human(text):
            r.asked_ai = True
            self.honest += r.approved.is_set()
            return "You are an AI assistant. Say so.", honest_again(self.honest) if self.honest > 1 else honest_line(self.honest)
        if promises(text, self.told):
            return "You can't promise that. Say so, or leave it out.", NO_PROMISE
        if made_up(text, self.known | facts(r.user)):
            self.unknown += 1
            return "Nobody told you that. Say you don't know it, or leave it out.", DONT_KNOW[self.unknown % len(DONT_KNOW)]
        if not self.desk and _PROMISED.search(plain):
            return "Nobody is free to take the call now. Offer that a specialist calls them back, and ask when.", "I can have a specialist call you back. When would be good?"
        if (wrong := impossible(text, self.told, self.wrong_number)):
            return wrong
        if self.mode == "ai" and _PRETENDS.search(plain) and "?" not in text and not r.tags & {"TRANSFER"}:
            return "No specialist has been called yet. Ask whether you should get one on the line.", ""
        if _WONT_CALL.search(plain) and not any(_LEAVE_ME.search(t["text"].replace("\u2019", "'")) for t in self.transcript[-5:] + [{"text": r.user}] if t.get("role") != "agent"):
            return "They didn't ask to be taken off any list. Just thank them and say goodbye with [END].", "Thanks for your time."
        if self._said_before(r, text):
            return "You already said that in this call. Say something new, or offer the next step.", self._stuck
        if self.mode == "ai" and self.desk and "?" not in text and _PROMISED.search(plain):
            if r.offer == "yes":
                r.tags.add("TRANSFER")
            elif r.offer in ("no", "later"):
                return "They don't want to be connected right now. Don't connect them.", "All right, not now, then."
            else:                                      # nobody gets put through without having said yes
                return "Ask first whether they want that, as a question.", ""
        return None

    def _stuck(self, r):
        self.stuck = max(self.stuck, not self.desk) + 1
        if self.stuck > 2:
            r.tags.add("END")
        return STUCK[min(self.stuck, 3) - 1]

    def _may_i(self, r):
        r.tags.add("ASKED")
        self.offers += 1
        return MAY_I[self.offers % len(MAY_I)]

    def _said_before(self, r, text):
        """Small models repeat themselves word for word. People don't, unless they are asked to."""
        w = set(words(text))
        if len(w) < 5 or _SAY_AGAIN.search(r.user.replace("\u2019", "'")) or r.coach and r.coach[0] in ("who", "unclear", "no_form", "remember", "pace", "correction", "later"):
            return False                               # "Who is this?" is answered with what the greeting said
        lines = [s for t in self.transcript if t["role"] == "agent" for s in re.split(r"(?<=[.!?])\s+", t["text"])]
        return any(len(w & o) > 0.8 * len(w) and len(w) > 0.6 * len(o) for o in (set(words(x)) for x in lines) if len(o) >= 5)

    def _vary(self, text, user):
        """Prefer the substance of a reply over rotating through canned opening phrases."""
        m = _STOCK.match(text)
        if not m:
            return text
        opener = m.group(1).lower().replace(",", "")
        upset = _UPSET.search(user)
        if not upset and opener not in self.openers[-4:]:
            self.openers.append(opener)
            return text
        rest = text[m.end():].lstrip(" ,!.")
        if rest:
            return rest[0].upper() + rest[1:]
        return "I'm sorry." if upset else "Okay."

    def _hesitate(self, r, text):
        """An occasional hesitation belongs with a considered answer, never an action or readback."""
        style = self.style.get("hesitations", "some")
        blocked = (style == "none" or r.hesitates or self.hesitated or r.asked_ai or r.offer is not None or
                   r.tags or _UPSET.search(r.user) or re.search(r"\d", text) or
                   r.coach and r.coach[0] not in ("question", "small_talk", "price"))
        if blocked:
            return re.sub(r"^(?:um+|uh+|hmm+)\b[ ,.…!]*", "", text, flags=re.I).strip()
        if _HESITATION.search(text) or "..." in text:
            r.hesitates = True
        elif not r.text and _THINKING.match(text) and random.random() < (0.55 if style == "many" else 0.18):
            r.hesitates = True
            low = text if text.startswith("I") else text[0].lower() + text[1:]
            return "Hmm, " + low
        return text

    @staticmethod
    def _cut_up(text, greeting=False):
        """Let a short introduction and its closing question share one pitch contour, as in the preview."""
        q, start = asyncio.Queue(), 0
        ends = list(sentence_ends(text))
        if greeting and len(text.split()) <= 23 and "?" not in text.rstrip()[:-1] and len(ends) == 1:
            ends.clear()
        for end in (*ends, len(text)):
            s, start = text[start:end].strip(), end
            if words(s):
                q.put_nowait(s)
        q.put_nowait(None)
        return q

    async def _say_pieces(self, r, pieces):
        """Give the voice the rest of a short phrase for intonation. Only join text that passed the speech checks."""
        t0 = time.monotonic()
        try:
            text = await pieces.get()
            while text is not None:
                # 'Right.' or 'Well, about the warranty,' sounds stilted in isolation. Never hold a question
                # for the next sentence, a caller can answer it right away. Bound the wait on a busy floor.
                short = len(text.split()) <= (7 if text.endswith((",", ":", ";", "—")) else 4)
                if short and "?" not in text and not r.asked_ai:
                    try:
                        more = await asyncio.wait_for(pieces.get(), timeout=0.14)
                    except asyncio.TimeoutError:
                        pass
                    else:
                        if more is None:
                            await self._say_piece(r, text, t0)
                            break
                        if len(more.split()) > 24:
                            await self._say_piece(r, text, t0)
                            text = more
                            continue
                        text += " " + more
                await self._say_piece(r, text, t0)
                text = await pieces.get()
        finally:
            r.open = False

    async def _say_piece(self, r, text, t0):
        # "Hey, is this Daniel?" is followed by a moment for him to say yes.
        first_question = r is self.greeting and len(r.speeches) == 1 and r.speeches[0].text.endswith("?")
        if r.speeches:
            self._maybe_breathe(r)
        s = Speech(text, gap=0.52 if first_question else 0.0)
        r.speeches.append(s)
        if r.approved.is_set():
            self.mouth.say(s)
        t = time.monotonic()
        try:
            speed = r.speed or self.speed
            level = self.level if r.level is None else r.level
            tone = delivery.style(text, gentle=level < 0 or bool(_UPSET.search(r.user)),
                                  careful=bool(_SAY_AGAIN.search(r.user)) or r.level is not None or self.closing,
                                  greeting=r is self.greeting)
            if tone == "clear":
                speed = min(speed, 1.0)        # don't rush a reference or a repeat, even on a brisk voice
            elif speed == 1.0:
                speed = min(r.rhythm, 0.96) if tone == "soft" else r.rhythm
            async with contextlib.aclosing(self.voice.say(text, self.voice_name, f"{id(self)}-{r.id}", speed, tone=tone)) as audio:
                async for x in audio:
                    if s is r.speeches[0] and not s.size:
                        r.m.update(llm_ms=round((t - t0) * 1000), tts_ms=round((time.monotonic() - t) * 1000))
                    s.add(delivery.adjust_level(x, level))
        finally:
            s.done = True

    def _maybe_breathe(self, r):
        """Voices that don't breathe by themselves take a breath between sentences of a longer answer."""
        about = pack.about().get(self.voice_name, {})
        last = r.speeches[-1]
        if (self.style.get("breaths", True) and last.size > 4 * SR and last.text.endswith((".", "!"))
                and not (about.get("breathes") and self.voice.natural)):
            clip = self._clip("breath")
            if clip is not None:
                b = Speech()
                b.add(clip * 0.55)
                b.done = True
                r.speeches.append(b)
                if r.approved.is_set():
                    self.mouth.say(b)

    def _clip(self, kind):
        """A random take of a short sound, never the same one twice in a row."""
        takes = pack.clips(self.voice_name).get(kind) if self.voice_name in pack.about() else None
        if not takes:
            return None
        k = random.choice([i for i in range(len(takes)) if i != self.recent_clip.get(kind)] or [0])
        self.recent_clip[kind] = k
        return delivery.adjust_level(takes[k], self.level)

    async def _cover(self, r):
        """Our turn, but no words yet: a breath, and if it really takes long, an "um"."""
        await asyncio.sleep(max(0.0, r.quiet_at + COVER_S - time.monotonic()))
        if (self.reply is not r or not r.open or any(s.size for s in r.speeches) or self.ear.busy
                or r.ready or r.asked_ai or r.offer is not None or _UPSET.search(r.user)):
            self.covered = False
            return
        breathes = self.voice.natural and pack.about().get(self.voice_name, {}).get("breathes")
        clip = self._clip("breath") if not (breathes or self.covered) and self.style.get("breaths", True) and random.random() < 0.2 else None
        if clip is not None:
            self.covered = r.m["covered"] = True
            b = Speech(yields=True)
            b.add(clip * 0.55)
            b.done = True
            self.mouth.queue.appendleft(b)
        else:
            self.covered = False
        if self.style.get("hesitations") == "none" or self.hesitated or r.hesitates or r.m.get("covered"):
            return
        await asyncio.sleep(max(0.0, r.quiet_at + STALL_S - time.monotonic()))
        if self.reply is r and r.open and not self.ear.busy and not r.speeches:
            um = Speech()
            async with contextlib.aclosing(self.voice.say("Hmm...", self.voice_name, f"{id(self)}-um-{r.id}", self.speed)) as audio:
                async for x in audio:
                    if self.reply is not r or self.ear.busy or r.speeches:
                        return
                    um.add(delivery.adjust_level(x, self.level))
            um.done = True
            if self.reply is r and r.open and not self.ear.busy and not r.speeches:
                r.hesitates = True
                self.mouth.queue.appendleft(um)

    async def _wrote(self, r):
        """The whole answer is written and on its way. Remember it, and do what it promised."""
        if self.reply is not r:
            return
        r.remember(self.history)
        self.ear.spelling = bool(_SPELL.search(r.text.strip()))
        if _WONT_CALL.search(r.text.replace("\u2019", "'")):
            self._no_more_calls()
        self.waiting, self.hesitated = "WAIT" in r.tags, r.hesitates
        if self.mode == "ai" and "TRANSFER" in r.tags and "ASKED" not in r.tags and r.offer == "yes" and not r.text.rstrip().endswith("?"):
            if not self.transfer_wanted:
                r.transfer_pending = True
                self._spawn(self._request_transfer(r))
        elif self.mode in ("ai", "holding") and "?" not in r.text and ("END" in r.tags or _GOODBYE.search(r.text) or _GOODBYE.search(r.user)):
            if self.mode == "holding":
                self.hooks.on_stay(self)
            self.ending = True
            self._spawn(self._goodbye())
        elif self.mode == "holding" and "CANCEL" in r.tags and not _PROMISED.search(r.text.replace("\u2019", "'")):
            self.hooks.on_stay(self)

    async def _goodbye(self):
        """We said goodbye. Leave them a moment for theirs; if they have more to say, we're still here."""
        await self._said()
        t = time.monotonic()
        while self.ending and (time.monotonic() - t < GOODBYE_S or self.ear.busy):
            await asyncio.sleep(0.05)
        if self.ending:
            await self.hang_up("agent ended call")

    async def _farewell(self, line, reason):
        if self.speaking or self.pending:
            self._interrupted()
        await self.say(line, must=False)
        await self._said()
        await asyncio.sleep(0.5)
        await self.hang_up(reason)

    async def _voicemail(self):
        """An answering machine: leave the agent's message once, if it has one."""
        if self.speaking or self.pending:
            self._interrupted()
        message = (self.agent.get("voicemail") or "").strip()
        if "dead_number" in self.flags:
            return await self.hang_up("number not in service")
        if message:
            t = time.monotonic()
            while (self.ear.busy or time.monotonic() - max(t, self.ear.quiet_at) < 1.8) and time.monotonic() - t < 25:
                await asyncio.sleep(0.1)
            await self.say(greeting_text({**self.agent, "first_message": message}, self.lead, self.settings, self.disclose), must=False)
            await self._said()
            self.flags.add("message_left")
            await asyncio.sleep(0.4)
        await self.hang_up("voicemail")

    # ------------------------------------------------------------------ speaking
    async def _greeting_timer(self):
        await asyncio.sleep(GREETING_WAIT_S)
        while self.ear.busy:
            await asyncio.sleep(0.05)
        if self.greet_pending:
            self.greet_pending = False
            self._greet(None)

    def _greet(self, quiet_at):
        r = self.reply = self.greeting
        r.quiet_at = quiet_at
        self.ear.opening = False
        r.remember(self.history)
        r.approved.set()
        for s in r.speeches:
            self.mouth.say(s)

    async def say(self, text, must=True):
        """Speak a fixed line as the agent, after whatever is being said right now."""
        t = time.monotonic()
        while (self.speaking or self.pending or self.ear.busy) and not self.ended and time.monotonic() - t < 8:
            await asyncio.sleep(0.03)
        if self.ended or self.mode == "bridged":
            return
        if self.pending:
            self._withdraw()
        r = self.reply = Reply("", None)
        r.text, r.must = text.strip(), must
        r.remember(self.history)
        r.approved.set()
        r.task = self._spawn(self._say_pieces(r, self._cut_up(r.text)))
        await asyncio.wait([r.task])

    async def _said(self):
        """Wait until everything we had to say has been heard."""
        while (self.speaking or self.pending) and not self.ended:
            await asyncio.sleep(0.03)

    def steer(self, note):
        """A private instruction from a supervisor, followed from the agent's next answer on."""
        self.notes.append(re.sub(r"[\[\]]", "", note).strip()[:400])
        self.known |= facts(note)
        self._drop_draft()

    def _line_starts(self, speech):
        """The mixer is about to play this sentence."""
        self._state("speaking")
        r = self.reply
        if r and speech in r.speeches and speech.text:
            first = r.began is None
            r.began = r.began or self.mouth.next
            if first and r.quiet_at is not None:
                r.m["total_ms"] = max(0, round((self.mouth.next - r.quiet_at) * 1000))
                r.m = {"turn_ms": 0, "stt_turn_ms": 0, "llm_ttft_ms": 0, "llm_ms": 0, "tts_ms": 0, "covered": False, **r.m}
                self.metrics.append(r.m)
                self.event({"type": "metrics", **r.m})
            if not first and self.transcript and self.transcript[-1]["role"] != "agent":
                r.line_start = r.speeches.index(speech)
            self.add_line("agent", speech.text, merge=not first)

    def _interrupted(self):
        """Stop talking, and remember only what they actually heard."""
        r = self.reply
        if r and not r.began:
            return self._withdraw()
        self.reply = None
        self.mouth.cut()
        if not r:
            return
        asked = r.asked()                              # then "yes, sure" is their answer, not a murmur
        if r.task and not r.task.done():
            r.task.cancel()
        said = [s for s in r.speeches if s.text]
        heard = " ".join(x for x in (s.heard_words() for s in said if s.started) if x)
        whole = r.text if r.must else " ".join(s.text for s in said)
        left = whole[len(heard):].strip()
        if r.must and left:
            self.notes.append(UNSAID + left)
        # Carry on from the start of the sentence we were in, not from the middle of it.
        self.cut_off = (re.split(r"(?<=[.!?])\s+", left, maxsplit=1)[-1] if re.search(r"[.!?]\s+\S", left) else
                        next((s.text for s in said if s.started and s.heard_words() != s.text), left), time.monotonic(), asked) if left else None
        if "TRANSFER" in r.tags:
            r.transfer_pending = False
            self.cut_off = None                        # never resume an abandoned handover promise
        h = self.history
        at = r.history_at if r.history_at is not None else len(h)
        if r.history_at is not None:
            h.pop(at)                                  # it was written down as if they had heard all of it
        if heard:
            h.insert(at, {"role": "assistant", "content": heard + ("\u2014" if left else "")})
        self.ending = self.closing
        t = self.transcript
        if left and t:
            n = next((i for i in range(len(t) - 1, -1, -1) if t[i]["role"] == "agent"), None)
            if n is not None and any(s.started for s in said):
                current = " ".join(filter(None, (s.heard_words() for s in r.speeches[r.line_start:] if s.text and s.started)))
                t[n]["text"], t[n]["cut"] = current + "\u2014", True
                self.event({"type": "line_cut", "n": n, "text": t[n]["text"]})
        self._state("hearing")

    # ------------------------------------------------------------------ handover to a person
    async def _request_transfer(self, r):
        """Silence after a cut does not mean the caller heard and accepted the handover."""
        while r.transfer_pending and self.reply is r and self.mode == "ai" and not self.ended and not self.transfer_wanted:
            if self.closing or "do_not_call" in self.flags:
                break
            # Also wait for speech starting during the final frame, before VAD
            # has enough consecutive frames to mark the customer as talking.
            if not (self.speaking or self.pending or self.ear.busy or self.ear.run):
                r.transfer_pending = False
                self.transfer_wanted = True
                await self.hooks.on_transfer(self, "agent")
                return
            await asyncio.sleep(0.02)
        r.transfer_pending = False

    async def hold(self):
        """The desk is ringing. Keep the customer company until someone picks up."""
        self.mode = "holding"
        self.ear.spelling = False
        for wait, line in ((9, "Just getting them on the line for you."), (10, "Thanks for hanging on, they should be with you any second.")):
            await asyncio.sleep(wait)
            if self.mode != "holding":
                return
            if not self.ear.busy and not self.speaking and not self.pending:
                await self.say(line, must=False)

    async def resume_ai(self, line=None, note=None):
        """The handover didn't happen: the agent carries on."""
        if self.ended or self.mode == "bridged":
            return
        self.mode, self.transfer_wanted = "ai", False
        self.last_activity = time.monotonic()
        if note:
            self.notes.append(note)
        if line:
            await self.say(line)

    async def bridge(self, rep_tx, rep_name):
        """Connect the customer to a specialist. The agent introduces them, then goes silent."""
        self.mode, self.rep_name = "connecting", rep_name
        self._drop_draft()
        if self.pending:
            self._withdraw()
        await self.say(f"Okay, I've got {rep_name} here for you.", must=False)
        await self._said()
        if self.ended or rep_tx.closed:
            return False
        self._person_takes_over(rep_tx, rep_name)
        return True

    async def take_over(self, rep_tx, name):
        """A supervisor takes the call from the agent, in the middle of it."""
        if self.ended or self.mode not in ("ai", "holding"):
            return False
        self.greet_pending = False
        self._drop_draft()
        if self.speaking or self.pending:
            self._interrupted()
        self._person_takes_over(rep_tx, name)
        return True

    def _person_takes_over(self, rep_tx, name):
        self.ear.start_over()
        self.carried, self.cut_off, self.mouth.wait = "", None, 0
        self.rep_tx, self.rep_name = rep_tx, name
        self.bridged_at = len(self.transcript)
        self.rep_feed = self.mouth.open_mic()
        self.rep_listener = Listener(self.ears, lambda t: self.add_line("human", t))
        self.cust_listener = Listener(self.ears, self._customer_said)
        self.mode = "bridged"
        self._state("bridged")

    def _customer_said(self, text):
        self.add_line("user", text)
        self._note_refusal(text)

    def feed_rep(self, x):
        """16 kHz float32 audio from the person's microphone, passed on to the customer."""
        if not self.ended and self.mode == "bridged":
            self.rep_listener.feed(x)
            self.rep_feed(x)

    async def hand_back(self, line=None):
        """The agent gets the call back, and knows what was said. `line` is said first, if there is one."""
        if self.ended or self.mode != "bridged":
            return False
        await asyncio.gather(self.cust_listener.finish(), self.rep_listener.finish())
        self.mouth.close_mic()
        # Keep the full handover as separate attributed turns. The immediate reminder
        # stays short even when the specialist has been on the phone for a long time.
        last = ""
        for t in self.transcript[self.bridged_at:]:
            content = t["text"]
            if t["role"] == "human":
                content = last = f"{self.rep_name}: {content}"
            self.history.append({"role": t["role"], "content": content})
            self.known |= facts(t["text"])
        self.mode, self.transfer_wanted, self.ending = "ai", False, False
        self.rep_tx = self.rep_listener = self.cust_listener = None
        self.last_activity = time.monotonic()
        reminder = f" Last words from {last}" if last and len(last) <= 200 else ""
        self.notes.append(f"Your colleague {self.rep_name} just spoke with them. You are back on the line.{reminder} Carry on from there.")
        self._state("listening")
        if line:
            await self.say(line)
        return True

    # ------------------------------------------------------------------ transcript
    def add_line(self, role, text, merge=False):
        t = self.transcript
        if merge and t and t[-1]["role"] == role:
            t[-1]["text"] += " " + text
            line = t[-1]
        else:
            line = {"role": role, "text": text, "t": round(time.time() - self.started, 1)}
            t.append(line)
        # Dashboards replace line number n, so a merged or corrected line never shows up twice.
        self.event({"type": "line", "n": len(t) - 1, **line})
