"""The streaming side of the natural voice can be exercised without loading a model or a GPU."""
import time

import numpy as np

from app.voice.server import FRAME, LONGEST_PAUSE, LOUDNESS, PREROLL, TAIL, Job, Speaker, Turn


def job(turn=None, client=None, name="Nora"):
    j = Job(client, {"id": 1, "turn": "reply", "voice": name, "text": "Thanks."})
    j.state = turn or Turn(LOUDNESS)
    return j


def frames(*levels):
    return np.repeat(np.array(levels, dtype=np.float32), FRAME)


def test_decoder_drift_is_removed_without_resetting_at_frame_boundaries():
    t = np.arange(20 * FRAME) / 24000
    x = 0.04 + 0.08 * np.sin(2 * np.pi * 160 * t)
    turn = Turn(LOUDNESS)
    filtered = np.concatenate([turn.filter_audio(piece) for piece in np.split(x, 5)])
    assert np.allclose(filtered, Turn(LOUDNESS).filter_audio(x))
    assert abs(filtered[-4800:].mean()) < 0.0001
    assert 0.055 < filtered[-4800:].std() < 0.057
    assert not Turn(LOUDNESS).filter_audio(np.zeros(FRAME)).any()


def test_quiet_onset_survives_across_chunks_and_does_not_count_as_playback():
    speaker, j = Speaker(None), job()
    j.since = time.monotonic()
    for _ in range(10):
        j.count += 1
        assert not speaker._tidy(j, frames(0, 0, 0.001, 0.002), False).size
    assert not j.can_wait() and len(j.pending) == PREROLL
    pcm = speaker._tidy(j, frames(0.1, 0.1, 0.1, 0.1), False)
    assert pcm[0] == 0 and 0 < pcm[FRAME - 1] < pcm[2 * FRAME - 1] < pcm[2 * FRAME]
    assert len(pcm) == j.sent == 6 * FRAME


def test_sentences_share_one_pause_including_the_previous_tail():
    speaker = Speaker(None)
    for text, maximum in [("Sure.", 11), ("Let me check.", 15), ("Is this Anne?", 18)]:
        first = job()
        speaker._tidy(first, frames(0.1), False)
        pause = speaker._tidy(first, frames(*([0] * 60)), False)
        assert len(pause) == TAIL * FRAME
        assert not speaker._tidy(first, frames(0.1), True, eos=True).size
        first.state.said.append((text, None))
        second = job(first.state)
        lead = speaker._tidy(second, frames(*([0] * 60), 0.1), False)
        assert len(pause) + len(lead) - FRAME == maximum * FRAME


def test_interior_pause_preserved_and_excess_trimmed_without_clipping_the_next_start():
    speaker = Speaker(None)
    for n in (5, 17, 50):
        j = job()
        a = speaker._tidy(j, frames(0.1, *([0] * (n - 1))), False)
        b = speaker._tidy(j, frames(0.002, 0.1), False)
        assert len(a) + len(b) == (min(n, LONGEST_PAUSE) + 2) * FRAME
        assert 0 < b[-FRAME - 1] < b[-FRAME]


def test_no_chunk_edge_dips_and_short_click_free_release():
    speaker, j = Speaker(None), job()
    patch = frames(*([LOUDNESS] * 4))
    a = speaker._tidy(j, patch, False)
    b = speaker._tidy(j, patch, False)
    release = speaker._tidy(j, patch, True, eos=True)
    assert a[0] == release[-1] == 0
    assert a[-1] == b[0] == b[-1] == release[0] > 0
    assert len(release) == FRAME
    assert not speaker._tidy(job(), patch, True, eos=True).size


def test_voice_context_scoped_to_one_client_and_speaker():
    a, b = object(), object()
    assert job(client=a).key == job(client=a).key
    assert job(client=a).key != job(client=b).key
    assert job(client=a).key != job(client=a, name="Owen").key


def test_reference_sets_delivery_without_becoming_part_of_the_call():
    import torch
    from types import SimpleNamespace

    speaker = Speaker(None)
    codes = torch.ones((40, 16), dtype=torch.long)
    speaker.references = {"Nora": ("A private example.", codes)}
    reads, resets = [], []
    speaker.eng = SimpleNamespace(
        tokens=str.strip,
        start=lambda *args: reads.append(args) or 300,
        reset_decoder=lambda row, state: resets.append(state),
    )
    client = object()
    first = job(client=client)
    speaker._start(first, 0)
    assert first.skip == 40 and not first.state.said
    assert reads[-1][1] == "A private example. Thanks." and reads[-1][4] is codes
    assert resets == [None]

    # A second sentence uses only what this caller heard, including its own decoder state.
    first.state.said.append(("Thanks.", torch.zeros((5, 16), dtype=torch.long)))
    first.state.decoder = object()
    second = job(client=client)
    second.text = "Is that right?"
    speaker._start(second, 0)
    assert reads[-1][1] == "Thanks. Is that right?" and second.skip == 5
    assert resets[-1] is first.state.decoder

    speaker._start(job(client=object()), 0)
    assert reads[-1][4] is codes and resets[-1] is None
    speaker._start(job(client=client, name="Owen"), 0)
    assert reads[-1][1] == "Thanks." and reads[-1][4] is None and resets[-1] is None


def test_packaged_references_load_and_match_their_display_voices():
    from app.voice import pack
    refs = pack.references()
    people = pack.people()
    assert {"Nora", "Owen", "Hadley", "Miles"} <= refs.keys()
    for name, (text, frames, speaker) in refs.items():
        info = pack.about()[name]
        assert text and 1 <= len(frames) <= 100
        assert info["natural"] and info.get("clear", name) in pack.about()
        if speaker is not None:
            assert people[name][0] is speaker
            assert info["natural"] == name
            assert info["manner"] in ("spero-f1", "spero-m1")
