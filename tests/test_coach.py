"""A missed callback is a complaint, not a new appointment or a sales lead."""
import pytest

from app.coach import advise
from app.pipeline import wants_no_calls


@pytest.mark.parametrize("line", [
    "I've called twice and nobody called me back.",
    "I’ve called twice and nobody’s ever called me back!",
    "No one has returned my calls.",
    "Nobody got back to us.",
    "You guys never call back.",
    "You said you'd call me back Friday at noon and never did.",
    "You were supposed to call me back Monday at four, but nobody called me back.",
    "I left two messages and still haven't heard back.",
    "I called you twice and still no callback.",
    "I never got the callback.",
])
def test_missed_callback_gets_an_apology_and_a_choice(line):
    assert not wants_no_calls(line)
    live, online = advise(line, {})
    away, offline = advise(line, {}, desk=False)
    assert live == away == "missed_callback"
    for note in (online, offline):
        assert "sorry" in note and "waiting" in note and "pitch" in note
        assert "Ask" in note and "[TRANSFER]" not in note and "[END]" not in note
    assert "on the line" in online and "on the line" not in offline
    assert "time" in offline and "No promises" in offline
    assert "repeat offer" in advise(line, {live: 1})[1]


@pytest.mark.parametrize("line", [
    "I missed your call.",
    "I didn't call them back.",
    "My brother never called me back.",
    "My doctor never got a callback.",
    "I called my doctor and never heard back.",
    "I called twice and the second person helped.",
    "What if nobody calls me back?",
    "Could you call me back?",
])
def test_outbound_requests_and_unrelated_turns_are_not_complaints(line):
    assert (advise(line, {}) or (None,))[0] != "missed_callback"


def test_refusals_and_goodbyes_still_win():
    complaint = "I called twice and nobody called me back. "
    for refusal in ("Stop calling me.", "Don't call me again.", "Take me off your list."):
        assert wants_no_calls(complaint + refusal)
        assert "No offer" in advise(complaint + refusal, {})[1]
    assert "No offer" in advise(complaint + "I don't want another callback.", {}, desk=False)[1]
    assert "No offer" in advise(complaint + "Don't transfer me.", {})[1]
    assert advise(complaint + "I'm not interested.", {})[0] == "not_interested"
    assert advise(complaint + "Wrong number.", {})[0] == "wrong"
    key, note = advise(complaint + "Bye.", {})
    assert key == "bye" and "[END]" in note


def test_busy_callers_and_new_scheduling_requests_keep_their_timing():
    key, note = advise("I'm at work.", {})
    assert key == "later" and "one short question" in note
    complaint = "Nobody called me back. "
    key, note = advise(complaint + "I'm driving right now.", {})
    assert key == "later" and "sorry" in note and "on the line" not in note
    key, note = advise(complaint + "Try me tomorrow.", {})
    assert key == "day" and "what time" in note
    key, note = advise(complaint + "Call me tomorrow at four.", {})
    assert key == "later" and "settled" in note and "[END]" in note
