"""Call memory under a deliberately small prompt budget. No models or phone line required."""
import asyncio
from types import SimpleNamespace

import pytest

from app.memory import conversation, message_cost, transcript_excerpt
from app.pipeline import CallSession, Reply


def msg(role, text):
    return {"role": role, "content": text}


SYSTEM = msg("system", "Use only facts from the call.")


def chatter(n):
    return [m for i in range(n) for m in (
        msg("user", f"Could we talk through option {i} before deciding?"),
        msg("assistant", f"Here is how option {i} works."))]


def test_short_call_exact_and_current_once_before_and_after_approval():
    s = SimpleNamespace(history=[SYSTEM, msg("user", "Hello?"), msg("assistant", "Hi, I'm Robin.")],
                        hooks=SimpleNamespace(), mode="ai")
    r = Reply("I need a new plan.", 0)
    r.take(["Be brief."])
    r.coach = ("test", "One question.")
    draft = CallSession._messages(s, r)
    assert draft[:-1] == s.history
    assert draft[-1] == msg("user", "I need a new plan.\n\n[Note: Be brief.]\n\n[Note: One question.]")
    r.approved.set()
    s.history.append(msg("user", r.content))
    assert CallSession._messages(s, r) == draft
    retry = CallSession._messages(s, r, "Try again.", budget=0)
    assert retry == [SYSTEM, msg("user", draft[-1]["content"] + "\n\n[Note: Try again.]")]
    assert s.history[-1] == msg("user", r.content)


def test_long_call_keeps_opening_answers_and_latest_correction_without_destructive_trimming():
    history = [SYSTEM, msg("user", "My name is Alina Chen."), msg("assistant", "What's your budget?"),
               msg("user", "About eighty.\n\n[Note: hidden cue]"), msg("assistant", "I'll call you back Tuesday.")]
    history += chatter(45) + [msg("user", "Actually make that Friday afternoon.")] + chatter(90)
    history += [msg("user", "One second."), msg("assistant", "I'll just ask—")]
    original = [dict(m) for m in history]
    s = SimpleNamespace(history=history, mode="ai")
    r = Reply("What was my budget?", 0)
    prompt = CallSession._messages(s, r, budget=500)
    assert prompt[0] == SYSTEM and prompt[-3:-1] == history[-2:]
    text = prompt[-1]["content"]
    assert "CUSTOMER: My name is Alina Chen." in text
    assert "AI agent: What's your budget?\nCUSTOMER: About eighty." in text
    assert "hidden cue" not in text and text.endswith(r.user)
    assert "Actually make that Friday afternoon." in text
    assert s.history == original
    # A later query can still reach the middle, even after a more restrictive retry.
    assert len(CallSession._messages(s, r, budget=0)) == 2
    later = CallSession._messages(s, Reply("What day will you call back?", 0), budget=500)[-1]["content"]
    assert later.index("Tuesday") < later.index("Friday afternoon")
    assert s.history == original


@pytest.mark.parametrize("budget", [0, 64, 200, 500, 1000, 8192])
def test_history_budget_and_no_cross_call_leakage(budget):
    history = [SYSTEM, msg("user", "My bicycle is turquoise.")] + chatter(130)
    query = "What color is my bicycle?"
    prompt = conversation(history, query, budget=budget)
    assert message_cost(prompt) <= message_cost([SYSTEM, msg("user", query)]) + budget
    assert prompt[-1]["content"].endswith(query)
    if budget >= 200:
        assert "turquoise" in str(prompt)
    assert "turquoise" not in str(conversation([SYSTEM] + chatter(130), query, budget=budget))


def test_retrieves_an_unusual_detail_inside_a_long_story():
    story = "The other part didn't work out. " * 80 + "I use a maroon wheelchair." + " We discussed this." * 80
    history = [SYSTEM] + chatter(60) + [msg("user", story)] + chatter(60)
    prompt = conversation(history, "What color was the wheelchair?", budget=600)
    assert "maroon wheelchair" in prompt[-1]["content"]


def test_large_slot_retains_cached_opening_and_searches_the_gap_without_repeating_it():
    history = [SYSTEM, msg("user", "My name is Genevieve.")] + chatter(150)
    history += [msg("user", "The appliance was a freezer.")] + chatter(130)
    original = [dict(m) for m in history]
    prompt = conversation(history, "Which appliance was it?", budget=5200)
    assert prompt[:100] == history[:100] and prompt[-10:-1] == history[-9:]
    assert str(prompt).count("Genevieve") == str(prompt).count("freezer") == 1
    assert "freezer" in prompt[-1]["content"]
    gap = next(i for i, m in enumerate(prompt) if "Some turns omitted" in m["content"])
    assert 800 < message_cost(prompt[gap:-1]) < 1850
    assert history == original


@pytest.mark.parametrize("greeting", [None, "I'm back."])
def test_full_specialist_handoff_is_available_later_with_attribution(greeting):
    async def finish():
        pass

    spoken = []

    async def say(text):
        spoken.append(text)

    transcript = [{"role": "human", "text": "Your deductible is 480 dollars."},
                  {"role": "user", "text": "My renewal is Thursday."}]
    transcript += [{"role": "user", "text": "Could we go through the next option?"}] * 85
    transcript += [{"role": "human", "text": "Thanks for waiting."}]
    listener = SimpleNamespace(finish=finish)
    s = SimpleNamespace(ended=False, mode="bridged", bridged_at=0, transcript=transcript, history=[SYSTEM],
                        mouth=SimpleNamespace(close_mic=lambda: None), notes=[], known=set(), rep_name="Robin",
                        cust_listener=listener, rep_listener=listener, _state=lambda _: None, say=say)
    assert asyncio.run(CallSession.hand_back(s, greeting))
    assert spoken == ([greeting] if greeting else [])
    assert {480, "thursday"} <= s.known
    assert "Robin: Thanks for waiting." in s.notes[0] and len(s.notes[0]) < 400
    prompt = CallSession._messages(s, Reply("What deductible did Robin mention?", 0), budget=500)
    assert "Human specialist: Robin: Your deductible is 480 dollars." in prompt[-1]["content"]
    assert "CUSTOMER: My renewal is Thursday." in prompt[-1]["content"]
    assert all(m["role"] in {"system", "user", "assistant"} for m in prompt)


def test_summary_keeps_relevant_older_customer_evidence_and_the_exact_close():
    call = [{"role": "user", "text": "My issue is the steep deposit."},
            {"role": "human", "text": "We agreed to call you Friday."}]
    assert transcript_excerpt(call) == "CUSTOMER: My issue is the steep deposit.\nHuman specialist: We agreed to call you Friday."
    call += [{"role": "agent", "text": "Let me explain this once more."}] * 500
    call += [{"role": "user", "text": "Actually Monday would be better."}, {"role": "agent", "text": "Sure. Goodbye!"}]
    summary = transcript_excerpt(call, 500)
    assert len(summary) <= 500
    assert "CUSTOMER: My issue is the steep deposit." in summary
    assert "Human specialist: We agreed to call you Friday." in summary
    assert summary.endswith("CUSTOMER: Actually Monday would be better.\nAI agent: Sure. Goodbye!")


def test_one_oversized_final_utterance_still_attributes_the_closing_words():
    call = [{"role": "user", "text": "Only call me in the evening."},
            {"role": "human", "text": "Some more details. " * 80 + "Goodbye."}]
    summary = transcript_excerpt(call, 500)
    assert len(summary) <= 500 and "CUSTOMER: Only call me in the evening." in summary
    assert "Human specialist: ... " in summary and summary.endswith("Goodbye.")
