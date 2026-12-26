"""Phone phrasing must keep consent, speaker intent and end-of-turn control intact."""
import asyncio
import json

import httpx
import pytest

from app.coach import advise, answer_to_offer, offered, spoken_opening, steer
from app.llm import LLM, build_system_prompt


RECAP = "Since you own your home and pay about $140, would you like me to connect you with a solar specialist?"


def test_formal_handoff_survives_arbitrary_token_boundaries():
    for i in range(1, len(RECAP)):
        assert spoken_opening(RECAP[:i]) is None
    clean = spoken_opening(RECAP)
    assert clean == "Should I put you through to a solar specialist?"
    assert offered(clean) and answer_to_offer("Yes, but what does it cost?") == ""
    assert spoken_opening("Would you like to speak with a licensed agent right now?") == "Want to talk to a licensed agent right now?"
    long = ("Thanks for that. Since you own your home, would you like me to get a specialist on the line "
            "to work out your free quote?")
    assert all(spoken_opening(long[:i]) is None for i in range(1, len(long)))
    assert spoken_opening(long) == "Should I put you through to a specialist?"


@pytest.mark.parametrize("line", [
    "Since you're busy, would you like a call back tomorrow?",
    "Since you'll leave Friday, would you like to speak to a specialist now?",
    "Since you asked, here's what I can tell you",
    "Would you like me to connect you with a solar specialist if your partner agrees?",
    "Would you like to speak with your own agent first?",
    "Given that you rent, does the owner know?",
    "Since your renewal is on Tuesday, we can call before then.",
    "I can't quote a price from here.",
    "I'm getting them now. [TRANSFER]",
    "Actually, Friday at three. [END]",
])
def test_other_sentences_and_conditions_are_untouched(line):
    assert spoken_opening(line) == line


@pytest.mark.parametrize("opening,follow_up", [
    ("Thank you for sharing that. ", "When does your policy run out?"),
    ("Thanks for that. ", "What’s your monthly bill?"),
    ("Thank you for that information. ", "Do you own the place?"),
    ("Thanks for letting me know. ", "How much on average?"),
])
def test_only_model_padding_drops_at_every_token_boundary(opening, follow_up):
    line = opening + follow_up
    for i in range(len(line)):
        assert spoken_opening(line[:i]) is None
    assert spoken_opening(line) == follow_up
    assert spoken_opening(line, desk=False) == follow_up
    assert spoken_opening(line, script=f'Always say "{opening.strip()}"') == line


def test_scripted_thanks_cannot_bypass_offline_availability():
    line = "Thanks for that. Would you like to talk to a licensed agent?"
    for i in range(len(line)):
        assert spoken_opening(line[:i], desk=False, script=line) is None
    assert spoken_opening(line, desk=True, script=line) == line
    assert spoken_opening(line, desk=False, script=line) == "Should I have a licensed agent call you back?"


@pytest.mark.parametrize("line", [
    "Thank you for taking the time. When works for you?",
    "Thanks for sharing that. I'm sorry you had to wait.",
    "Thanks for letting me know. Bye. [END]",
    "Thanks for that. What you said earlier still applies.",
    "Thanks for that. I'm the team's AI assistant.",
    "Thank you for that information. I can't email it.",
    "Thanks for that. How about we wait, unless you'd prefer a callback?",
])
def test_personal_thanks_answers_and_closings_are_untouched(line):
    assert spoken_opening(line) == line


def test_stream_filter_respects_desk_availability_and_bypasses_direct_answers():
    async def render(text, question="I own it, about $140 a month.", desk=True, practice=False, rules=""):
        chunks = [text[i:i + 3] for i in range(0, len(text), 3)]
        events = "".join("data: " + json.dumps({"choices": [{"delta": {"content": c}}]}) + "\n\n" for c in chunks)
        prompt = build_system_prompt({"name": "Jane"}, {"rules": rules}, {}, desk=desk)
        messages = [{"role": "system", "content": prompt}, {"role": "user", "content": question}]
        llm = LLM()
        await llm.client.aclose()
        reply = httpx.MockTransport(lambda _: httpx.Response(200, text=events + "data: [DONE]\n\n"))
        async with httpx.AsyncClient(transport=reply) as client:
            llm.client = client
            return "".join([s async for s in llm.stream(messages, patience=1 if practice else 0)])

    async def go():
        assert await render(RECAP) == spoken_opening(RECAP)
        callback = await render(RECAP, desk=False)
        assert callback == "Should I have a solar specialist call you back?" and not offered(callback)
        assert await render("Since the team is offline, when would work?", desk=False) == "When would work?"
        assert await render(RECAP, practice=True) == RECAP
        assert await render(RECAP, question="What did you just ask?") == RECAP
        assert await render("Since you asked") == "Since you asked"
        assert await render("Since you asked, it's on Friday. [END]") == "Since you asked, it's on Friday. [END]"
        padded = "Thanks for sharing that. When does your policy run out?"
        assert await render(padded) == "When does your policy run out?"
        assert await render(padded, question="What did you just ask?") == padded
        assert await render(padded, rules=f'Say exactly "{padded}"') == padded
        assert await render(RECAP, rules=f'Say exactly "{RECAP}"') == RECAP
        assert await render(RECAP, rules=f'Say exactly "{RECAP}"', desk=False) == callback
        assert await render("Thanks for sharing that.") == "Thanks for sharing that."
    asyncio.run(go())


def test_questions_and_decisions_get_different_guidance():
    process = advise("How does this work?", {})[1]
    ready = advise("I'm interested.", {})[1]
    assert process != ready and "right now" not in process
    assert "callback" in advise("I'm interested.", {}, desk=False)[1]
    assert "right now" not in advise("How much is it?", {"price": 1})[1]
    assert advise("Did I tell you how much I pay?", {})[0] == "remember"


def test_numbers_need_the_right_conversation_context():
    assert steer("Three hundred.", ["When did you move?"], True) is None
    assert steer("I rent the house.", ["Is that yours?"], True) is None
    assert steer("Actually it's 260.", ["How much do you pay?"], True) is None
    assert "if it's time" in steer("Three hundred.", ["What's your budget?"], True)[1].lower()
    assert "call you" in steer("I own the place, my bill is about $140.", [], False)[1]
