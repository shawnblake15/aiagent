"""How to say an approved line. Never add customer words, instructions, or tags to the audio."""
import re

import numpy as np


_PREFIX = r"(?:(?:oh|hey|sorry|please|um|just|could you|can you|would you|would you mind|will you|a little|a bit) )*"
_END = r"(?: a (?:bit|little(?: bit)?))?(?: please)?"
_SPEAK = r"(?:speak|talk|speaking|talking) (?:a (?:bit|little(?: bit)?) )?"
_UP = re.compile(_PREFIX + r"(?:" + _SPEAK + r"(?:up|louder|more loudly)"
                 r"|louder|(?:turn|bring) (?:it|the volume) up|raise your voice|i (?:can't|can barely|cannot) hear you"
                 r"|you(?:'re| are) (?:too|very|really) quiet)" + _END)
_DOWN = re.compile(_PREFIX + r"(?:" + _SPEAK + r"(?:more quietly|quieter|softer|more softly)"
                   r"|quieter|softer|(?:turn|bring) (?:it|the volume) down|lower your voice|keep your voice down"
                   r"|you(?:'re| are) (?:too|very|really) loud)" + _END)
_NORMAL = re.compile(_PREFIX + r"(?:go back to (?:your )?normal volume|normal volume|speak at (?:your )?normal volume)(?: please)?")
_PRECISION = re.compile(r"\d|@|\b(?:reference|confirmation code|account number|email address|dollars?|cents?|"
                        r"hundred|thousand|zero|one two|do not call|stop calling|won't call|off (?:our|the) list)\b", re.I)
_GENTLE = re.compile(r"\b(?:sorry|apologi[sz]e|frustrating|tough|upset|no rush|take your time|my mistake|my fault)\b", re.I)
_WARM = re.compile(r"^(?:hey|hi|hello|oh nice|that's (?:great|lovely)|good (?:morning|afternoon|evening))\b", re.I)
_INTRO = re.compile(r"^(Hi|Hey|Hello),? (?![Tt]here\b|[Aa]gain\b|[Ee]veryone\b)"
                    r"([A-Z][^\W\d_]*(?:[-'’][^\W\d_]+)*), (it['’]s|[Ii]['’]m|this is)\b")


def introduction(text):
    """Give the name a small upward inflection before the agent identifies themselves.

    This punctuation belongs only to the synthesizer. It never changes the transcript,
    adds a question to turn detection or splits the disclosure into a separate reply.
    """
    return _INTRO.sub(lambda m: f"{m[1]}, {m[2]}? {m[3].capitalize()}", text, count=1)


def volume_request(text):
    """A standalone request. 'They told me to speak up' or 'don't speak up' is not a command."""
    t = " ".join(re.findall(r"[a-z']+", text.lower().replace("’", "'")))
    if _UP.fullmatch(t):
        return 1
    if _DOWN.fullmatch(t):
        return -1
    if _NORMAL.fullmatch(t):
        return 0
    return None


def adjust_level(audio, level):
    """3 dB per step. Roll off peaks above 0.72 without raising the room tone or a live specialist."""
    if not level:
        return audio
    y = audio * np.float32(10 ** (3 * level / 20))
    if level > 0:
        peaks = np.abs(y) > 0.72
        if peaks.any():
            high = y[peaks]
            y[peaks] = np.sign(high) * (0.72 + 0.24 * np.tanh((np.abs(high) - 0.72) / 0.24))
    return y


def rhythm(word_count, seconds):
    """Follow sustained speaking pace slightly. Ignore one-word answers and unreliable durations."""
    if word_count < 6 or seconds < 1.2:
        return 1.0
    rate = word_count / seconds
    if 0.8 <= rate <= 1.95:
        return 0.95
    if 3.25 <= rate <= 5.5:
        return 1.045
    return 1.0


def style(text, *, gentle=False, careful=False, greeting=False):
    """Read exact information conservatively. Never greet an upset caller with a bright voice."""
    if careful or _PRECISION.search(text):
        return "clear"
    if gentle or _GENTLE.search(text):
        return "soft"
    if greeting or _WARM.search(text):
        return "warm"
    return "normal"
