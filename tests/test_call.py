"""Whole calls with a scripted customer, model and voice, in real time but without any models. The customer's words are
coded in the loudness of the audio, so the real listening, thinking, speaking and interrupting code runs unchanged."""
import asyncio
import time

import numpy as np
import pytest

from app.db import DEFAULT_SETTINGS
from app.honesty import DONT_KNOW, LINES_AGAIN
from app.pipeline import DNC_LINE, GETTING_ONE, MAY_I, STUCK, TAKE_YOUR_TIME, CallSession

WORD_S, PAUSE_S = 0.24, 0.05
VOCAB = []


def say(text):
    """Text as the customer's audio: every word is a stretch of its own loudness."""
    out = []
    for w in text.split():
        if w not in VOCAB:
            VOCAB.append(w)
        out.append(np.full(int(16000 * WORD_S), 0.1 + 0.001 * VOCAB.index(w), np.float32))
    return np.concatenate(out)


def softly(clear):
    """A sound the voice detector isn't sure about: "Mm-hmm.", or something nobody could make out."""
    return np.full(int(16000 * 0.4), 0.03 if clear else 0.04, np.float32)


class Ears:
    hum = staticmethod(lambda x: False)

    class vad:
        new_state = staticmethod(lambda: None)
        prob = staticmethod(lambda st, x: 0.95 if np.abs(x).mean() > 0.05 else 0.3 if np.abs(x).mean() > 0.02 else 0.02)

    class stt:
        @staticmethod
        def transcribe(x):
            time.sleep(0.02)
            if 0.02 < np.abs(x).max() < 0.05:
                return "Mm-hmm." if np.abs(x).max() < 0.035 else ""
            v = np.round((x[80::160] - 0.1) / 0.001).astype(int)
            v = v[(v >= 0) & (v < len(VOCAB))]
            cut = np.flatnonzero(np.diff(v, prepend=-1, append=-1))
            return " ".join(VOCAB[v[a]] for a, b in zip(cut, cut[1:]) if b - a >= 10)

    class turn:
        complete_prob = staticmethod(lambda x: 0.6)


class Voice:
    natural = True
    first = 0.05

    async def say(self, text, voice, turn, speed=1.0, clear=False, *, tone=None):
        await asyncio.sleep(self.first)
        for _ in text.split():
            yield np.full(int(24000 * 0.22), 0.2, np.float32)
            await asyncio.sleep(0.01)


class LLM:
    """Answers from a list, or from a function of the messages. `slow` = seconds before the first word, `gaps` = between pieces."""

    def __init__(self, answers, slow=0.1, gap=0.0):
        self.answers, self.slow, self.gap, self.asked = answers, slow, gap, []

    async def warm(self, messages, slot):
        pass

    async def stream(self, messages, slot=-1, max_tokens=160, temperature=0.7, fresh=False):
        self.asked.append([dict(m) for m in messages])
        await asyncio.sleep(self.slow)
        text = self.answers(messages) if callable(self.answers) else self.answers[min(sum(m["role"] == "user" for m in messages) - 2, len(self.answers) - 1)]
        for i, part in enumerate(text.split("|")):
            if i:
                await asyncio.sleep(self.gap)
            yield part


class Phone:
    rate = 24000

    def __init__(self):
        self.closed, self.n = False, 0

    async def send_audio(self, pcm):
        self.n += len(pcm)

    async def clear(self):
        pass

    async def hangup(self):
        self.closed = True


class Hooks:
    def __init__(self):
        self.events, self.calls, self.ended = [], [], asyncio.Event()

    def on_event(self, s, d):
        self.events.append((time.monotonic(), d))

    async def on_transfer(self, s, source):
        self.calls.append("transfer")

    def on_stay(self, s):
        self.calls.append("stay")

    def on_no_calls(self, s):
        self.calls.append("no_calls")

    async def on_end(self, s):
        self.ended.set()


class Call:
    def __init__(self, answers, first="Hey, is this Daniel? It's Jessica from Brightside.", slow=0.1, gap=0.0, style=None, desk=True, **agent):
        self.hooks, self.phone, self.llm, self.voice = Hooks(), Phone(), LLM(answers, slow, gap), Voice()
        a = {"name": "Jessica", "voice": "Hadley", "speed": 1.0, "first_message": first, "instructions": "", "knowledge": "Costs 60 dollars.",
             "style": {"murmurs": 0, "breaths": False, "hesitations": "none", **(style or {})}, **agent}
        self.s = CallSession(Ears, self.voice, self.llm, a, dict(DEFAULT_SETTINGS), {"name": "Daniel Reed"}, self.phone, self.hooks, desk=desk)
        self.mic = np.zeros(0, np.float32)

    async def __aenter__(self):
        await self.s.start()
        self.task = asyncio.create_task(self._line())
        return self

    async def __aexit__(self, *_):
        await self.s.stop("test over")
        self.task.cancel()

    async def _line(self):
        t0, k = time.monotonic(), 0
        while not self.s.ended:
            part, self.mic = self.mic[:320], self.mic[320:]
            x = np.zeros(320, np.float32)
            x[:len(part)] = part
            self.s.feed(x)
            k += 1
            await asyncio.sleep(max(0, t0 + k * 0.02 - time.monotonic()))

    async def talk(self, text, wait=True):
        self.mic = np.concatenate([self.mic, say(text)])
        while wait and len(self.mic) and not self.s.ended:
            await asyncio.sleep(0.01)

    async def until(self, what, timeout=6):
        t = time.monotonic()
        while not what():
            assert time.monotonic() - t < timeout, f"never happened; so far: {self.lines()}"
            await asyncio.sleep(0.01)

    async def starts(self):
        await self.until(lambda: self.s.speaking)

    async def quiet(self):
        """Until the agent has said everything."""
        await asyncio.sleep(0.05)
        await self.until(lambda: not self.s.speaking and not self.s.pending)

    async def greeted(self):
        await self.talk("Hello?")
        await self.starts()
        await self.quiet()

    def lines(self):
        return [f"{'A' if t['role'] == 'agent' else 'C' if t['role'] == 'user' else 'H'}: {t['text']}" for t in self.s.transcript]

    def agent(self):
        return " / ".join(t["text"] for t in self.s.transcript if t["role"] == "agent")


async def plain_call():
    async with Call(["Okay, and do you own the house?", "Great, thanks for your time. Bye! [END]"]) as c:
        await c.greeted()
        await c.talk("Yes I asked for that.")
        await c.starts()
        await c.quiet()
        await c.talk("Yes we own it.")
        await asyncio.wait_for(c.hooks.ended.wait(), 6)
        assert c.lines() == ["C: Hello?", "A: Hey, is this Daniel? It's Jessica from Brightside.", "C: Yes I asked for that.",
                             "A: Okay, and do you own the house?", "C: Yes we own it.", "A: Great, thanks for your time. Bye!"]
        assert c.s.end_reason == "agent ended call" and c.phone.closed
        assert all(m["total_ms"] < 900 for m in c.s.metrics)


async def speaks_first_if_nobody_says_hello():
    async with Call(["Sure."]) as c:
        await c.until(lambda: c.agent().endswith("Brightside."), 5)


async def goes_on_before_our_answer_is_heard():
    async with Call(lambda m: "I see. " + str(len(m)), slow=0.9) as c:
        await c.greeted()
        await c.talk("The bill is one fifty.")
        await asyncio.sleep(0.75)                      # our turn already, but the answer isn't ready
        await c.talk("Sometimes more in summer.")
        await c.starts()
        await c.quiet()
        assert c.lines()[2:] == ["C: The bill is one fifty. Sometimes more in summer.", "A: I see. 4"]
        assert c.llm.asked[-1][-1]["content"] == "The bill is one fifty. Sometimes more in summer."


async def noise_in_a_gap_between_two_sentences():
    for noise in ("Mm-hmm", "Hello?"):
        async with Call(["Okay great. |It costs about sixty dollars a month."], gap=1.2) as c:
            await c.greeted()
            await c.talk("How much is it?")
            await c.until(lambda: "Okay great" in c.agent())
            await asyncio.sleep(0.6)
            await c.talk(noise)
            await c.until(lambda: "a month." in c.agent())
            await c.quiet()
            assert c.agent().count("Okay great") == 1 and len(c.llm.asked) == 1, c.lines()


async def yes_while_we_finish_the_sentence():
    async with Call(["Never asked."]) as c:
        await c.greeted()
        asyncio.create_task(c.s.say("Want me to grab a specialist for you? They can go through it with you right now."))
        await c.until(lambda: "They can go" in c.agent())
        await asyncio.sleep(0.2)
        await c.talk("Yeah sure")
        await c.until(lambda: "transfer" in c.hooks.calls)
        assert "C: Yeah sure" in c.lines()


async def yes_before_the_question_is_over():
    for text in ("Yeah sure", "Oh yeah sure okay"):
        for at in (0.8, 1.3, 1.8):
            async with Call(["Never asked."]) as c:
                await c.greeted()
                asyncio.create_task(c.s.say(MAY_I[1]))
                await c.until(lambda: c.s.reply and c.s.reply.text == MAY_I[1] and c.s.reply.began)
                await asyncio.sleep(at)
                await c.talk(text)
                await c.until(lambda: c.hooks.calls == ["transfer"])
                assert not c.llm.asked, c.lines()


async def says_who_it_is_a_second_time():
    async with Call(["It's Jessica from Brightside. So, do you own your home?"], first="Hi, it's Jessica from Brightside. You asked for a quote, right?") as c:
        await c.greeted()
        await c.talk("Who is this?")
        await c.until(lambda: "own your home" in c.agent())
        assert len(c.llm.asked) == 1 and c.agent().count("It's Jessica from Brightside.") == 1, c.lines()


async def listener_noises_do_not_stop_us():
    async with Call(["Most people around here save about sixty dollars a month on their power bill, so it adds up nicely."]) as c:
        await c.greeted()
        await c.talk("Tell me more.")
        await c.starts()
        for w in ("Mm-hmm", "Oh nice", "Got it", "Okay"):
            await asyncio.sleep(0.4)
            await c.talk(w)
        await c.quiet()
        assert not any(t.get("cut") for t in c.s.transcript) and c.agent().endswith("nicely."), c.lines()


async def real_interruption_stops_us():
    async with Call(["Most people around here save about sixty dollars a month on their power bill, so it adds up nicely.", "Sure, go ahead."]) as c:
        await c.greeted()
        await c.talk("Tell me more.")
        await c.starts()
        await asyncio.sleep(1.5)
        t = time.monotonic()
        await c.talk("Wait I have a question.", wait=False)
        await c.until(lambda: not c.s.speaking)
        assert time.monotonic() - t < 1.0
        await c.until(lambda: "go ahead" in c.agent())
        cut = next(x for x in c.s.transcript if x.get("cut"))
        assert cut["text"].startswith("Most people") and "nicely" not in cut["text"]


async def hello_during_the_opening_line():
    for at in (1.65, 1.95, 2.5):
        async with Call(["Sure."]) as c:
            await asyncio.sleep(at)
            await c.talk("Hello?")
            await c.until(lambda: c.agent().endswith("Brightside."), 6)
            assert not any(t.get("cut") for t in c.s.transcript), c.lines()


async def yes_this_is_daniel():
    async with Call(["Sure."]) as c:
        await c.talk("Hello?")
        await c.until(lambda: "is this Daniel?" in c.agent())
        await asyncio.sleep(1.1)
        await c.talk("Yes, this is Daniel.")
        await c.until(lambda: c.agent().endswith("Brightside."))
        await c.quiet()
        assert not c.llm.asked and not any(t.get("cut") for t in c.s.transcript), c.lines()


async def who_is_this_during_the_opening_line():
    async with Call(["Oh, it's Jessica from Brightside."]) as c:
        await c.talk("Hello?")
        await c.until(lambda: "is this Daniel?" in c.agent())
        await asyncio.sleep(1.1)
        await c.talk("Who is this please?")
        await c.until(lambda: "Oh, it's" in c.agent())
        assert "work it in: It's Jessica from Brightside." in c.llm.asked[-1][-1]["content"]


async def wrong_number_does_not_promise_a_transfer():
    async with Call(["I'll forward your call."]) as c:
        await c.greeted()
        await c.talk("You've got the wrong number.")
        await asyncio.wait_for(c.hooks.ended.wait(), 14)
        assert "wrong number" in c.agent().lower() and not c.llm.asked


async def stop_calling_me_as_the_first_words():
    async with Call(["Never asked."]) as c:
        await c.talk("Stop calling me.")
        await asyncio.wait_for(c.hooks.ended.wait(), 14)
        assert c.agent() == DNC_LINE and c.hooks.calls == ["no_calls"] and c.s.end_reason == "asked not to be called" and not c.llm.asked


async def stop_calling_me_and_hangs_up():
    async with Call(["Hm."]) as c:
        await c.talk("Hello?")
        await c.starts()
        await c.talk("Take me off your list.")
        await c.s.stop("caller hung up")
        assert c.hooks.calls == ["no_calls"] and c.lines()[-1] == "C: Take me off your list."


async def comes_back_during_our_last_goodbye():
    async with Call(["Oh good, there you are."]) as c:
        await c.greeted()
        c.s.nudges, c.s.last_activity = 2, time.monotonic() - 9
        await c.until(lambda: "try you another time" in c.agent())
        await asyncio.sleep(1.5)
        await c.talk("Wait wait I am here sorry I was looking for the bill.")
        await c.until(lambda: "there you are" in c.agent())
        assert not c.s.ended


async def talks_during_a_normal_goodbye():
    async with Call(["Thanks, bye! [END]", "It costs sixty dollars."]) as c:
        await c.greeted()
        await c.talk("I am not interested.")
        await c.starts()
        await c.quiet()
        await asyncio.sleep(0.5)
        await c.talk("Oh wait how much is it?")
        await c.until(lambda: "sixty" in c.agent())
        assert not c.s.ended


async def television_in_the_background():
    async with Call(["Hm."]) as c:
        await c.talk(" ".join(["blah"] * 110), wait=False)
        await c.until(lambda: c.agent().endswith("Brightside."), 24)


async def voicemail_with_and_without_a_message():
    async with Call(["Hm."]) as c:
        await c.talk("Hi, you've reached Daniel. Please leave a message after the tone. Thank you.")
        await asyncio.wait_for(c.hooks.ended.wait(), 5)
        assert c.s.flags == {"voicemail"} and not c.agent() and c.s.end_reason == "voicemail"
    async with Call(["Hm."], voicemail="Hi {lead_first_name}, call us back.") as c:
        await c.talk("Hi, you've reached Daniel. Please leave a message after the tone. Thank you.")
        await asyncio.wait_for(c.hooks.ended.wait(), 9)
        assert c.agent() == "Hi Daniel, call us back." and "message_left" in c.s.flags


async def machine_that_never_says_message():
    async with Call(["Hm."]) as c:
        await c.talk("Hi this is Dave. I'm out right now but I'll get back to you as soon as I can. Bye.")
        await asyncio.wait_for(c.hooks.ended.wait(), 5)
        assert c.s.end_reason == "voicemail" and not c.agent()


async def a_shop_that_answers_with_a_long_sentence_is_a_person():
    async with Call(["Sure."]) as c:
        await c.talk("Good morning, Johnson's plumbing, this is Karen speaking, how can I help you today?")
        await c.until(lambda: c.agent().endswith("Brightside."))


async def a_person_who_cannot_talk_is_not_a_voicemail():
    async with Call(["No worries, when should I call back?"]) as c:
        await c.greeted()
        await c.talk("Sorry I can't take this call right now. I'm driving.")
        await c.until(lambda: "No worries" in c.agent())
        assert not c.s.flags


async def digits_and_other_alphabets_are_words():
    async with Call(["Okay.", "Okay then."]) as c:
        await c.greeted()
        await c.talk("$150.")
        await c.until(lambda: "Okay." in c.agent())
        await c.quiet()
        await c.talk("Яс плиз.")
        await c.until(lambda: "Okay then." in c.agent())


async def made_up_number_is_never_said():
    async with Call(["It takes about three weeks. Anything else?", "It's sixty dollars."]) as c:
        await c.greeted()
        await c.talk("How long does it take?")
        await c.starts()
        await c.quiet()
        assert "three weeks" not in c.agent() and any(x in c.agent() for x in DONT_KNOW) and len(c.llm.asked) == 3
        await c.talk("And the price?")
        await c.until(lambda: "sixty dollars" in c.agent())


async def robot_question_gets_an_honest_answer():
    async with Call(["Yeah, just a person helping you out. So, do you own your home?"]) as c:
        await c.greeted()
        await c.talk("Are you a real person?")
        await c.until(lambda: "two quick things" in c.agent())
        await c.quiet()
        assert "AI assistant" in c.agent() and not c.llm.asked and not c.hooks.calls
        await c.talk("And are you sure you're not a robot, because it really sounds like one to me?")
        await c.until(lambda: "own your home" in c.agent())
        assert any(x in c.agent() for x in LINES_AGAIN) and "helping" not in c.agent() and c.agent().count("AI assistant") == 1


async def handover_needs_a_yes():
    async with Call(["Okay, let me get someone on the line. [TRANSFER]", "Okay, stay on the line. [TRANSFER]"]) as c:
        await c.greeted()
        await c.talk("Our bill is sixty.")
        await c.until(lambda: any(x in c.agent() for x in MAY_I))
        await c.quiet()
        assert not c.hooks.calls and len(c.llm.asked) == 3
        await c.talk("Yes please.")
        await c.until(lambda: c.hooks.calls == ["transfer"])
        assert len(c.llm.asked) == 3 and any(x in c.agent() for x in GETTING_ONE)       # a clear yes needs no thinking


async def what_it_cannot_do_is_written_again():
    def model(messages):
        return "I don't have that here, sorry." if "You can't look anything up" in messages[-1]["content"] else "Let me check that for you. One second."
    async with Call(model) as c:
        await c.greeted()
        await c.talk("How long is the warranty?")
        await c.until(lambda: "don't have that here" in c.agent())
        await c.quiet()
        assert "check" not in c.agent() and "One second" not in c.agent()


async def goes_on_from_what_was_already_said():
    def model(messages):
        if messages[-1]["role"] == "assistant":
            return "I don't have that here."
        return "Well, about the warranty, let me check that for you."
    async with Call(model) as c:
        await c.greeted()
        await c.talk("How long is the warranty?")
        await c.until(lambda: "Well, about the warranty, I don't have that here." in c.agent())
        await c.quiet()
        assert c.llm.asked[-1][-1] == {"role": "assistant", "content": "Well, about the warranty,"} and "check" not in c.agent()


async def one_question_at_a_time():
    async with Call(["Okay, nice. Do you own the home? And what is your power bill?"]) as c:
        await c.greeted()
        await c.talk("Yes that is me.")
        await c.until(lambda: "own the home?" in c.agent())
        await c.quiet()
        assert "power bill" not in c.agent()


async def does_not_say_the_same_thing_twice():
    async with Call(["I really can't give you the exact price right now."]) as c:
        await c.greeted()
        for q in ("What does it cost?", "Just give me the price."):
            await c.talk(q)
            await c.starts()
            await c.quiet()
        assert c.agent().count("exact price right now") == 1 and "again" in c.llm.asked[1][-1]["content"], c.lines()


async def a_dead_number_gets_no_message():
    async with Call(["Never asked."], voicemail="Hi, this is Jessica from Brightside. I'll try you again tomorrow.") as c:
        await c.talk("The number you have dialed is not in service.")
        await c.until(lambda: c.s.ended)
        assert c.s.end_reason == "number not in service" and "dead_number" in c.s.flags and "voicemail" not in c.s.flags and "tomorrow" not in c.agent()


async def a_goodbye_is_a_goodbye_without_the_tag():
    async with Call(["Okay, Tuesday it is. I'll call you then. Bye."]) as c:
        await c.greeted()
        await c.talk("Call me on Tuesday then. Goodbye.")
        await c.until(lambda: c.s.ended)
        assert c.s.end_reason == "agent ended call"


async def going_in_circles_comes_to_an_end():
    """Whatever they ask, the model has only one thing to say: somebody else is offered, then a call back, then they are let go."""
    async with Call(["I really don't know anything about that one."]) as c:
        await c.greeted()
        for i, q in enumerate(("Who installs it?", "And which brand is it?", "How long is the warranty then?", "Where are the panels made?")):
            await c.talk(q)
            await c.until(lambda: i == 0 or STUCK[i - 1][:20] in c.agent())
            await c.starts()
            await c.quiet()
        await c.until(lambda: c.s.ended)
        assert c.agent().count("anything about that one") == 1 and c.s.end_reason == "agent ended call"


async def advice_is_for_the_moment_only():
    async with Call(["It depends, really.", "Sure thing."]) as c:
        await c.greeted()
        await c.talk("How much is it?")
        await c.starts()
        await c.quiet()
        await c.talk("Fine by me.")
        await c.until(lambda: "Sure thing" in c.agent())
        assert "They want a price" in c.llm.asked[0][-1]["content"] and not any("They want a price" in m["content"] for m in c.llm.asked[1] + c.s.history)


async def one_odd_word_is_only_a_listening_sound():
    """The transcriber turned a real "mm-hmm" into "Meal.", and the agent stopped in the middle of its first sentence."""
    async with Call(["Most people around here save about sixty dollars a month on their power bill, so it adds up nicely."]) as c:
        await c.talk("Hello?")
        await c.starts()
        await asyncio.sleep(0.5)
        await c.talk("Meal.")
        await c.until(lambda: "Brightside." in c.agent())
        await c.talk("Tell me more.")
        await c.until(lambda: "save about" in c.agent())
        await c.talk("Man.")
        await c.until(lambda: "adds up nicely." in c.agent())
        assert "Meal." not in str(c.lines()) and "Man." not in str(c.lines())


async def a_soft_mm_hmm_is_an_answer():
    async with Call(["Okay, nice. What do you pay for power?"], first="Hi, it's Jessica from Brightside. You asked for a quote, right?") as c:
        await c.greeted()
        await c.quiet()
        await asyncio.sleep(0.5)
        t, c.mic = time.monotonic(), softly(True)
        await c.until(lambda: "pay for power" in c.agent())
        assert "C: Mm-hmm." in c.lines() and time.monotonic() - t < 4


async def a_soft_yes_to_the_specialist_is_checked():
    async with Call(["Never asked."]) as c:
        await c.greeted()
        await c.s.say("Want me to grab a specialist for you?")
        await c.quiet()
        await asyncio.sleep(0.3)
        c.mic = softly(True)
        await c.until(lambda: "was that a yes?" in c.agent())
        await c.quiet()
        assert not c.hooks.calls
        await c.talk("Yes.")
        await c.until(lambda: c.hooks.calls == ["transfer"])
        assert not c.llm.asked


async def a_sound_it_cannot_make_out_is_asked_about():
    async with Call(["Never asked."], first="Hi, it's Jessica from Brightside. You asked for a quote, right?") as c:
        await c.greeted()
        await c.quiet()
        await asyncio.sleep(0.3)
        t, c.mic = time.monotonic(), softly(False)
        await c.until(lambda: "was that a yes?" in c.agent())
        assert time.monotonic() - t < 4.5 and not c.llm.asked


async def one_word_that_matters_stops_us():
    async with Call(["Most people around here save about sixty dollars a month on their power bill, so it adds up nicely.", "Okay, sorry, bye. [END]"]) as c:
        await c.greeted()
        await c.talk("Tell me more.")
        await c.until(lambda: "save about" in c.agent())
        await c.talk("Expensive!")
        await c.until(lambda: "C: Expensive!" in c.lines())
        assert "adds up nicely." not in c.agent()


async def waits_when_asked_to():
    async with Call(["Never asked."]) as c:
        await c.greeted()
        await c.talk("Hold on, someone is at the door.")
        await c.until(lambda: any(x in c.agent() for x in TAKE_YOUR_TIME))
        await asyncio.sleep(10)
        assert "still there" not in c.agent() and not c.llm.asked


async def nobody_free_means_a_call_back():
    async with Call(["Okay, let me get someone on the line. [TRANSFER]"], desk=False) as c:
        await c.greeted()
        await c.talk("Can I talk to a person?")
        await c.until(lambda: "call you back" in c.agent())
        await c.quiet()
        assert not c.hooks.calls and "on the line" not in c.agent()


class Desk:
    closed = False

    def __init__(self):
        self.n = 0

    def send_audio(self, pcm):
        self.n += len(pcm)


async def takes_over_and_gives_back():
    async with Call(["Most people around here save about sixty dollars a month on their power bill.", "Right, as my colleague said."]) as c:
        await c.greeted()
        await c.talk("Tell me more.")
        await c.starts()
        desk = Desk()
        assert await c.s.take_over(desk, "Owner")
        await c.talk("Oh hi there.")
        for i in range(100):
            c.s.feed_rep(np.full(320, 0.1 + 0.001 * VOCAB.index("Oh") if i < 30 else 0, np.float32))
            await asyncio.sleep(0.02)
        assert desk.n and c.s.mode == "bridged" and "H: Oh" in c.lines() and "C: Oh hi there." in c.lines()
        assert await c.s.hand_back("Okay, I'm back.")
        await c.until(lambda: "I'm back" in c.agent())
        await c.quiet()
        await c.talk("Okay so what now?")
        await c.until(lambda: "as my colleague" in c.agent())
        assert "Owner: Oh" in c.llm.asked[-1][-1]["content"]


async def slow_model_on_hold_never_talks_into_the_handover():
    async with Call(lambda m: "They will be with you in a second.", slow=2.0) as c:
        await c.greeted()
        c.s.mode = "holding"
        await c.talk("How long will it take?")
        await asyncio.sleep(0.9)
        t = time.monotonic()
        assert await c.s.bridge(Desk(), "Nino")
        assert time.monotonic() - t < 4.5
        await asyncio.sleep(2)
        assert "in a second" not in c.agent()


async def no_audio_from_the_voice_does_not_block_the_call():
    async with Call(["First.", "Second."]) as c:
        await c.greeted()
        good = c.voice.say

        async def silent(*a, **k):
            return
            yield
        c.voice.say = silent
        await c.talk("Tell me more.")
        await asyncio.sleep(1.5)
        assert not c.s.speaking and not c.s.pending
        c.voice.say = good
        await c.talk("Are they there?")
        await c.until(lambda: "Second." in c.agent())


async def supervisor_line_waits_for_its_turn():
    async with Call(["Let me explain how it works for you."]) as c:
        await c.greeted()
        await c.talk("Tell me more.")
        await c.starts()
        await c.s.say("We also have an offer this week.")
        await c.quiet()
        assert c.agent().endswith("how it works for you. / We also have an offer this week.")


async def interrupted_fixed_line_stays_interrupted():
    async with Call(["Sure, what is it?"]) as c:
        await c.greeted()
        c.s._spawn(c.s.say("We have an offer this week. It ends on Friday. It is only for homeowners."))
        await c.starts()
        await asyncio.sleep(0.6)
        await c.talk("Wait I have a question.")
        await c.until(lambda: "what is it" in c.agent())
        await c.quiet()
        await asyncio.sleep(1)
        assert "homeowners" not in c.agent()
        assert "work it in:" in c.llm.asked[-1][-1]["content"] and "homeowners" in c.llm.asked[-1][-1]["content"]


async def goodbye_nobody_heard_does_not_end_the_call():
    async with Call(lambda m: "It costs sixty dollars." if "how much" in m[-1]["content"] else "Okay, thanks, bye! [END]", slow=0.5) as c:
        await c.greeted()
        await c.talk("I am not interested.")
        await asyncio.sleep(0.62)
        await c.talk("But how much is it?")
        await c.until(lambda: "sixty" in c.agent())
        await c.quiet()
        await asyncio.sleep(1.8)
        assert not c.s.ended and "bye" not in c.agent()


async def refusal_line_is_finished_even_if_they_keep_talking():
    async with Call(["Never asked."]) as c:
        await c.greeted()
        await c.talk("Take me off your list.")
        await c.until(lambda: "Sorry about that" in c.agent())
        await c.talk("I told you people last week already.", wait=False)
        await asyncio.wait_for(c.hooks.ended.wait(), 12)
        assert c.agent().replace(" / ", " ").endswith(DNC_LINE) and "C: I told you people last week already." in c.lines()


async def one_failed_reading_does_not_make_it_deaf():
    async with Call(["Okay great."]) as c:
        await c.greeted()

        class Broken(Ears):
            class stt:
                @staticmethod
                def transcribe(x):
                    raise RuntimeError("no")
        c.s.ear.eng = Broken
        await c.talk("One two three.")
        await asyncio.sleep(0.5)
        c.s.ear.eng = Ears
        assert not c.s.ear.talking
        await c.talk("Are you there with me?")
        await c.until(lambda: "Okay great" in c.agent())


SCENARIOS = [v for k, v in list(globals().items()) if asyncio.iscoroutinefunction(v) and v.__module__ == __name__]
RESULTS = {}


@pytest.fixture(scope="module")
def results():
    async def one(f):
        try:
            await f()
        except BaseException as e:
            return e

    async def everything():
        return await asyncio.gather(*(one(f) for f in SCENARIOS))
    return dict(zip([f.__name__ for f in SCENARIOS], asyncio.run(everything())))


@pytest.mark.parametrize("name", [f.__name__ for f in SCENARIOS])
def test_call(results, name):
    if results[name]:
        raise results[name]
