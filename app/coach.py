"""What a good caller would do with what the customer just said. A small model forgets the rules it read when the call began,
but it follows a short private note about the moment it is in. So the turning points that come up in every sales call are
recognised here, in plain code, and it costs no time.

- offered(), answer_to_offer():  did we offer a specialist, and did they say "yes", "no" or "later"?
- wants_person():                they ask for a person themselves
- asks_to_wait():                "hold on a second"
- advise():                      (what this is about, the note for the model) for everything else, or None
"""
import re

_PERSON = r"(?:specialist|agent|human|person|someone|somebody|manager|supervisor|expert|advis[oe]r|colleague|representative|one of (?:our|my|your|the|them))"
_OFFER = re.compile(rf"(?:\b(?:get|getting|grab|grabbing|bring|bringing|connect|connecting|put|putting|transfer|pass|hand|have|like|want|having|talk|talking|speak|speaking|chat|chatting|hear)\b[^?.!]{{0,40}}\b{_PERSON}\b|"
                    rf"\b{_PERSON}\b (?:could|can|should|to) |\bput you through\b|\bconnect you\b|\bon the line\b|\b(?:get|grab) (?:one|them)\b)[^?.!]*\?", re.I)
_ASKS_ABOUT = re.compile(r"^\W*(?:(?:so|and|okay|ok|um|uh|well|hmm|but|then|or)\W+)*(?:did|have|has|had|were|was|is there|are there|who|when|what|how (?:long|much|many|often)|are you (?!ready|okay|ok|open|up|good|free|fine|interested|all right|happy)|"
                         r"do you (?:\w+ )?(?:have|work|use|know)\b(?! (?:a |one |two )?(?:minute|moment|second|time)))", re.I)

_WHEN = (r"(?:tomorrow|tonight|later|next week|next month|(?:mon|tues|wednes|thurs|fri|satur|sun)day|weekend|this (?:morning|afternoon|evening)|"
         r"in (?:an?|a few|a couple(?: of)?|\d+|two|three|ten|twenty|thirty) (?:minute|hour|day|week)s?)")
_A_DAY = r"\b(?:tomorrow|tonight|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b"
_HOUR = (r"(?:\b(?:at|around|about|by) (?:half past |a quarter (?:to|past) )?(?:\d{1,2}(?:[:.]?\d\d)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|noon)\b"
         r"|\b\d{1,2}(?::\d\d)? ?(?:am|pm|a\.m|p\.m|o'clock)|\bnoon\b)")
_YES_START = re.compile(r"^\W*(?:(?:oh|uh|um|well|hmm|ah|and|so)\W+)*(?:yes|yeah|yep|yup|sure|okay|ok|alright|all right|absolutely|definitely|of course|please|go ahead|fine|perfect|great|"
                        r"(?:that )?sounds? (?:good|great|fine|perfect)|why not|that'd be|that would be|that works|works for me|let's|mm-hmm|uh-huh|i'd (?:like|love)|(?:just )?(?:put|connect|transfer) me)\b", re.I)
_YES = re.compile(r"\b(?:yes|yeah|sure|go ahead|why not|sounds? (?:good|great|fine|perfect)|let's (?:do|go|hear|see|talk)|do it|i'd (?:like|love) (?:that|to)|i(?:'ll| will| can) (?:wait|hold|stay)|"
                  rf"(?:put|connect|transfer) me|(?:send|get|give|grab|bring)\b[^.?!]{{0,20}}\b(?:{_PERSON}|them|one)|(?:talk|speak) (?:to|with) (?:them|one|{_PERSON})|not afraid)\b", re.I)
_NO = re.compile(r"^\W*(?:(?:oh|uh|um|well|hmm|ah)\W+)*(?:no|nope|nah)\b(?!,? (?:problem|worries))|\bno,? (?:thanks?|thank you|need)\b|\b(?:don't|do not|won't|not going to) (?:want|need|like|bother|think|talk)\b|"
                 r"\bnot (?:interested|now|today|yet|really|for me|sure|necessary|ready)\b|\b(?:never ?mind|forget it|hang(?:ing)? up|leave it)\b|\bmaybe (?:later|not|another)\b", re.I)
_BUSY = re.compile(r"\b(?:busy|not (?:a )?(?:good|great|right) time|bad time|in the middle of|(?:i'm|i am|while)(?: just| still| currently)? driving|driving (?:right )?now|at work|in a meeting|can't (?:talk|right now)|(?:gotta|got to|have to|need to|should) (?:go|run|leave|get back)|"
                   r"heading out|on my way)\b", re.I)
_ASKS_PERSON = re.compile(rf"\b(?:speak|talk|connect|transfer|put me|get me|give me|send me|let me have)\b[^.?!]{{0,24}}\b{_PERSON}\b|\bput me through\b", re.I)
_WAIT = re.compile(r"\b(?:hold on|hang on|(?:one|just an?|just one|give me an?|give me one|wait an?|wait one) (?:sec|second|moment|minute))\b|^\W*(?:wait\W*$|let me (?:just )?(?:check|see|look|grab|find|get)\b(?! (?:back|with)))", re.I)
_BECAUSE = re.compile(r"\b(?:door(?:bell)?|other line|another call|(?:my|the) (?:other )?phone(?:'s| is)|kids? (?:is|are)|baby|dog(?:'s| is)?|some(?:one|body)(?:'s| is)|pen|paper|pull(?:ing)? over|outside|too loud|"
                      r"(?:let me|gotta|got to|have to|need to|i'll|i will|i'm) (?:just |go |going to |gonna )*(?:get|grab|find|check|look|see|ask|turn|pull|open|close|put|write|step))\b", re.I)
_BYE = re.compile(r"\b(?:good ?)?bye\b", re.I)


def _plain(text):
    return re.sub(r"\s+", " ", text.replace("\u2019", "'")).strip()


_SLOWER = re.compile(r"\b(?:speak|talk|say (?:it|that)|repeat (?:it|that)|go) (?:a (?:little|bit) |more )?(?:slowly|slower)\b"
                     r"|\b(?:speaking|talking|going) (?:way |a bit )?too (?:fast|quickly)\b"
                     r"|^(?:(?:please|sorry|hey|wait|can you|could you|would you|just)[, ]+)*(?:slow down|slower)\b", re.I)
_FASTER = re.compile(r"\b(?:speak|talk) (?:a (?:little|bit) |more )?(?:quickly|faster)\b|\b(?:speaking|talking) too slow(?:ly)?\b", re.I)
_DECLINES_TRANSFER = re.compile(r"\b(?:don't|do not|never|rather not|not to) (?:want (?:you )?to |please )?(?:connect|transfer|put|pass|send) me\b"
                                r"|\b(?:wait|hold on),? (?:no|don't)\b|\b(?:not (?:now|interested)|no,? thanks?)\b", re.I)
_CONDITIONAL = re.compile(r"\b(?:but|unless|only if|before|first|how much|what if)\b", re.I)


def requested_speed(text, speed):
    """A preference expressed on this call, without changing the saved agent."""
    if _SLOWER.search(text):
        return max(0.8, min(0.92, speed - 0.1))
    if _FASTER.search(text):
        return min(1.3, speed + 0.1)
    return speed


def offered(line):
    """Does our last line offer to get a specialist on the phone right now?"""
    m = next((m for s in re.findall(r"[^.?!]*\?", _plain(line)) if not _ASKS_ABOUT.search(s) and (m := _OFFER.search(s))), None)
    return bool(m) and not re.search(r"\b(?:call|ring|phone|reach|contact)\w* (?:you|them|back|out)\b", m.group(0), re.I)


# The small model sometimes copies the whole qualification script into its first
# invitation. Only shorten a complete, unqualified question about a live transfer.
_LEADS = ("since you", "given that you", "now that you", "based on your", "would you like")
_GENERIC_THANKS = ("thanks for that.", "thanks for sharing that.", "thank you for sharing that.",
                   "thanks for letting me know.", "thank you for letting me know.", "thank you for that information.")
_FOLLOW_UP = ("what ", "what's ", "when ", "when's ", "which ", "how ", "do you ", "are you ", "have you ", "is that ")
_INVITATION = re.compile(
    r"^\s*(?:(?:since you|given that you|now that you|based on your)\b[^.!?;\[\]]{1,110},\s*)?"
    r"would you like (me to connect you (?:to|with)|me to get|to (?:speak|talk) (?:to|with)) "
    r"((?:an?|our|one of our) (?:[\w-]+ ){0,2}(?:specialists?|agents?|advis[oe]rs?|representatives?))"
    r"(?: on the line)?( (?:right )?now)?(?: to (?:work out|go over) (?:your|that|the) (?:free )?quote)?\?", re.I)


def spoken_opening(text, desk=True, *, script=""):
    """Wait only while the opening could be a padded follow-up or formal invitation."""
    body = text.lstrip()
    lower = body.lower()
    offline = "since the team is offline,"
    if not desk and offline.startswith(lower):
        return None
    if not desk and lower.startswith(offline):
        rest = body[len(offline):].lstrip()
        return rest[:1].upper() + rest[1:] if rest else None
    if any(p.startswith(lower) for p in _GENERIC_THANKS):
        return None
    thanks = next((p for p in _GENERIC_THANKS if lower.startswith(p)), None)
    if thanks:
        body = body[len(thanks):].lstrip()
        lower = body.lower().replace("’", "'")
        # Keep a genuine thank-you, a statement or a goodbye. Only trim the
        # generic opener when the next sentence is a plain follow-up question.
        if any(p.startswith(lower) or lower.startswith(p) for p in _FOLLOW_UP):
            if re.match(r"^[^.!?;,\[\]]{1,110}\?", body):
                return text if thanks in script.lower() else body
            if len(body) <= 110 and not re.search(r"[.!?;,\[\]]", body):
                return None
            return text
    lead = lower.rsplit(", ", 1)[-1]
    if len(text) < 200 and not re.search(r"[.!?;\[\]]", body) and any(p.startswith(lead) or lead.startswith(p) for p in _LEADS):
        return None
    m = _INVITATION.match(body)
    if not m:
        return text
    if desk and (m[0].lower() in script.lower() or thanks and thanks in script.lower()):
        return text
    setup = body[:m.start(1)]
    if _CONDITIONAL.search(setup) or _BUSY.search(setup) or re.search(rf"\b{_WHEN}\b", setup, re.I):
        return text
    verb, person, when = m.groups()
    if not desk:
        return f"Should I have {person} call you back?" + body[m.end():]
    ask = "Should I put you through to " if verb.lower().startswith("me") else "Want to talk to "
    return ask + person + (when or "") + "?" + body[m.end():]


def answer_to_offer(text):
    """What they say to that offer: "yes", "no", "later", or "" if it isn't clear."""
    t = _plain(text)
    starts = bool(_YES_START.search(t))
    t = re.sub(r"\b(?:talk|speak|see) (?:to )?you (?:later|soon)\b", " ", t, flags=re.I)
    if re.search(r"\b(?:hang(?:ing)? up|i'm done)\b", t, re.I) and not re.search(rf"\bput me through\b|\bconnect\b", t, re.I):
        return "no"
    if _BUSY.search(t) or re.search(rf"\b{_WHEN}\b", t, re.I) and not re.search(r"\b(?:right now|now is|now's)\b", t, re.I):
        return "later"
    if _DECLINES_TRANSFER.search(t):
        return "no"
    if _NO.search(t) and not (starts and not re.search(r"\bbut\b", t, re.I)):
        return "no"
    if _CONDITIONAL.search(t):
        return ""             # answer their question first, then check before connecting them
    return "yes" if starts or _YES.search(t) else ""


def clear_yes(text):
    """A yes with nothing left to answer first."""
    t = _plain(text)
    return len(t.split()) <= 14 and "?" not in t and not _CONDITIONAL.search(t) and not _DECLINES_TRANSFER.search(t)


def wants_person(text):
    t = _plain(text)
    if _DECLINES_TRANSFER.search(t) or _CONDITIONAL.search(t):
        return False
    m = _ASKS_PERSON.search(t)                         # not "I'll talk to my agent", "do I have to talk to somebody?"
    return bool(m) and not re.search(r"\bmy\b", m.group(0), re.I) and not _NO.search(t) and not re.search(r"\bdo i (?:have|need) to\b|\b(?:did|already|when) (?:i |you )?(?:talk|speak)\b", t, re.I)


def asks_to_wait(text):
    """ "Hold on, someone's at the door." Nothing to answer, only time to give."""
    t = _plain(text)
    m = _WAIT.search(t)
    if not m or "?" in t or len(t.split()) > 14 or re.search(r"\d|\b(?:hundred|thousand|bucks|dollars)\b", t):
        return False
    rest = t[:m.start()] + " " + t[m.end():]
    return bool(_BECAUSE.search(rest)) or len(re.findall(r"\b(?!(?:uh|um|oh|okay|ok|please|sorry|yeah|yes|just|real|quick|hey|well|so|right|now|wait|hold|hang|for|me|a|an|the|my|that|it|on|up)\b)[\w']+", rest, re.I)) <= 1


# What it is about, how to recognise it, and what a good caller does the first time and after that. First match wins.
_CARDS = [
    ("wrong", r"\bwrong (?:number|person|guy|house)\b|\bthis(?:'s| is)?(?:n't| not) (?:him|her|me|(?-i:[A-Z])\w+)(?=[;,.!]|$)|\bit(?:'s| is)?(?:n't| not) (?:him|her)(?=[;,.!]|$)|"
     r"\b(?:no ?(?:one|body)|there(?:'s| is) no \w+)\b[^.?!]{0,16}\b(?:by that name|(?:called|named) (?-i:[A-Z]))|\bthere(?:'s| is) no (?-i:[A-Z])\w+ (?:here|at this)\b|\bnot (?:his|her|my) (?:phone|number)\b",
     "They aren't the person you're looking for. Say sorry in a few words, that you'll fix it, and goodbye with [END]."),
    ("told_you", r"\bi (?:just|already) (?:told|said|answered|gave)\b|\byou (?:just |already )+asked\b|\basked (?:me )?that (?:already|before)\b|\b(?:like|as) i said\b|\bi told you\b",
     "Own the mistake briefly. Use their earlier answer silently. Don't ask it again or turn the apology into a pitch."),
    ("remember", r"\b(?:do|did) you (?:even |still |actually |really )*(?:remember|recall|know what (?:we|i))\b|\bwhat (?:did|have|were) (?:we|i) (?:just |even )?(?:talk\w*|sa(?:y|id)|t(?:ell|old))\b|\bforg(?:e|o)t (?:what|already)\b",
     "Answer the exact question from what they told you. Use their latest correction. For a general recap, give their key details in one sentence. Don't guess or pitch.",
     "Use their own words to answer the specific point. If it's missing, say which detail you're unsure of. Stop there."),
    ("unclear", r"^\W*(?:(?:uh|um|oh|wait|sorry|okay|and|so|but)\W+)*(?:what|huh|pardon|eh|come again|excuse me|sorry|how so)\W*$|\bwhat do you mean\b|\b(?:for|about|with|from|to) what\W*$|\bsay (?:that|it) again\b|\brepeat (?:that|it|yourself)\b|\bwhat did you (?:just )?say\b|"
                r"\b(?:don't|do not|didn't|did not|can't) (?:really |quite )?(?:get|understand|follow|catch|hear)\b(?! (?:why|how much))|\b(?:make|makes|making|made) (?:no|any|zero) sense\b|\bgibberish\b|\b(?:lost|losing) me\b|\bconfus\w+|\bwhat (?:are|were) you (?:even )?(?:talking|saying|on about)\b|"
                r"\bwhat (?:call ?back|quote|specialist|offer|time|day|appointment)\W*$",
     "A quick sorry, then say just the bit they missed in simpler words. Leave it there.",
     "They still don't follow. Start over in one plain sentence: who you are and what you'd like to do for them. Then one easy question.",
     "This isn't getting through; the line may be bad. Say so in a few words, and ask if you should try again another time.",
     "It doesn't work today. Say in a few words that the line is too bad and that you'll try again another time, then goodbye with [END]."),
    ("no_form", r"\b(?:don't know|no idea|not sure|no clue)\b[^.?!]{0,8}\bwhat (?:you're|you are|you|this is|it's|that is)\b[^.?!]{0,14}\babout\b|\b(?:never|didn't|did not|don't (?:remember|recall|think i)|no idea)\b[^.?!]{0,34}\b(?:ask\w*|fill\w*|form|request\w*|sign\w*|quote|contact\w*|submit\w*|anything)\b",
     "They don't recognize the request. Explain the reason for calling briefly. Give them an easy way to leave it there. Never insist they filled anything in."),
    ("who", r"\bwho is it\b|\bwho (?:is|are|am|was|'s)\b[^.?!]{0,12}\b(?:this|you|i (?:talking|speaking)|calling)\b(?! (?:\w+ )?(?:specialist|agent|person|guy|expert))|\bwho's (?:this|calling)\b(?! (?:specialist|agent|person|guy|expert))|\bwhat(?:'s| is) (?:this|it) (?:all )?(?:about|regarding|for)\b|\bwhy (?:are|did|do) you\b[^.?!]{0,12}\bcall\w*|"
            r"\b(?:where|how) (?:did|do|have) you (?:get|got|find|found|have|know)\b[^.?!]{0,16}\b(?:my|this|me)\b|\bwho\b[^.?!]{0,24}\bmy (?:number|name|details)\b|\bhow (?:can|may|could) i help\b|\bwhat can i (?:do|help)\b|\bwhat do you (?:want|need)\b|"
            r"\b(?:what|which) company\b|\bwhere are you calling from\b|\bdo i know you\b",
     "Say who you are and why you called in one short line. If they asked how you got their details, answer only from your notes. Give them room to respond."),
    ("sales", r"\b(?:sell(?:ing)?|sales (?:call|pitch|person)|salesman|telemarket\w*|scam\w*|spam|what's the catch|a catch)\b",
     "Be straight about the sales purpose. If they're suspicious, explain what prompted this call from the facts you have. No pressure, no follow-up pitch."),
    ("send", r"\b(?:send|e-?mail|text|mail|shoot|forward|drop)\b[^.?!]{0,16}\b(?:me|it|that|over|us)\b(?! (?:a |an |the |one of |your |some)?(?:specialist|agent|person|someone|somebody|one)\b)|\b(?:your|the) (?:website|web site|link|brochure)\b|\bin writing\b|\bby (?:e-?mail|text)\b",
     "You can only talk. Say you can't send what they asked for, then ask when someone could call instead."),
    ("ill_call", r"\b(?:i'll|i will|i can|i could|i'd|let me|can i|could i)\b[^.?!]{0,24}\b(?:call|ring|phone|get back to|reach|contact)\b[^.?!]{0,10}\byou\b|\bget back to you\b|\bgive you a (?:shout|call|ring|buzz)\b|\b(?:what's|what is|give me|can i have|leave me) your (?:phone |direct )?number\b",
     "Offer to call them instead, that saves them the trouble, and ask which day is good.",
     "Suggest one exact day and time when you call them, as a question. If they already named one, take it."),
    ("decide", r"\bthink about it\b|\b(?:talk|ask|check|speak|run|discuss|look)\b[^.?!]{0,20}\bmy (?:wife|husband|partner|spouse|boss|family|son|daughter|dad|mom|mother|father|brother|sister|roommate|landlord|accountant)\b|"
            r"\bmy (?:wife|husband|partner|spouse|boss|landlord)\b[^.?!]{0,34}\b(?:decid\w*|first|charge|handles?|handle|deals?|takes care|review)\b",
     "That's fine, don't push. Ask one thing: which day you may call again, once they've had the chance.",
     "Suggest one exact day and time for that call yourself, as a question. If they already named one, take it."),
    ("price", None,
     "They want a price. Give the actual price if known and stop. Savings aren't a price. If unknown, say what's missing in a few words. {offer}",
     "They want the price again. Give the figure if you have it. If you don't, be direct about that and stop. Don't repeat an offer.",
     "Give the price if supplied. Otherwise acknowledge you can't quote it, and let them choose a specialist or leave it there.",
     "If the price is available, give it. If you still can't help, apologize briefly and say goodbye with [END]."),
    ("next", r"\bwhat(?:'s| is| are| happens| do (?:i|we)| should (?:i|we)| would (?:i|we)| comes)\b[^.?!]{0,24}\b(?:next|now|from here|then)\b|\bnext steps?\b|\bhow (?:does|do|would|will|can) (?:it|this|that|we|i) (?:work|go|start|proceed|get started)\b|"
             r"\blet's (?:proceed|do (?:it|this)|get started|go ahead)\b|\b(?:i'm|i am) (?:very |really |definitely |quite )?interested\b|\bsign me up\b|\bwhere do i sign\b",
     "They want to move ahead. Skip the explanation and the recap. {offer}"),
    ("how_are_you", r"\bhow (?:are|about|'re) you\b|\bhow(?:'s| is) (?:it going|your|everything)\b|\band (?:you|yourself)\?|\byourself\?|\bhow was your\b",
     "A few friendly words are enough. No personal stories. If they haven't heard why you called yet, say it briefly.",
     "Answer in a few friendly words, nothing made up, and pick up where you two left off."),
    ("not_interested", r"\bnot (?:really |that |at all )?interested\b(?! in (?!it|that|this|solar|(?:car |home |any )?insurance|any|your|a quote|what|buying|the (?:offer|quote)))|\bno,? thank(?:s| you)\b|"
     r"\bdon't (?:need|want) (?:(?:any |your )?(?:solar|insurance)\b|(?:it|that|this|any(?: \w+)?|one|a quote|your \w+)\b(?=\W*(?:$|[.,;!?]| (?:thanks?|any ?more|at all|right now|now|today|and|so|because|sorry|okay|either)\b)))|\b(?:i'll|i think i'll|gonna) pass\b|\bnot for me\b",
     "Accept their no. A quick thanks and one goodbye, then [END]. No follow-up."),
    ("later", None,
     "Ask when to try them again in one short question. Keep any timing they gave you. Skip the pitch and the preamble.",
     "It's settled. Confirm their latest callback day and time once, including morning or afternoon if given. Then goodbye with [END]."),
    ("you_choose", r"\byou tell me\b|\bup to you\b|\bwhatever (?:you (?:think|say|want|like)|works|is (?:good|fine|best))\b|\byou (?:can )?(?:choose|pick|decide)\b|^\W*(?:any ?time|any day|whenever)\b[^.?!]{0,24}[.!]*$",
     "They leave it to you, so you decide. If you asked for a day, name one exact day and time. If you asked for something only they can know, skip it and take the next step."),
    ("small_talk", r"\b(?:are|were) you (?:a |an |into |really |also )*(?:\w+ )?(?:fan|married|single|vegan|happy|tired|bored|religious|having fun|enjoying)\b|\b(?:do|did|can|would) you (?:ever |even |also |really )*(?:like|love|watch|play|follow|eat|drink|sleep|sing|dream|dance|cook|drive|celebrate|believe)\b|"
                   r"\bdo you have (?:a |any |an )?(?:kids|children|pets?|dogs?|cats?|family|wife|husband|boyfriend|girlfriend|hobb\w+|favou?rite)\b|\bwhere (?:are|do) you (?:sitting|live|right now|at right now)\b|\bwhere (?:are you|do you) (?:\w+ )?(?:sit\w*|live|grew|grow)\b|"
                   r"\bhow old are you\b|\bwhat(?:'s| is) your (?:favou?rite|age|sign|hobby|last name|surname)\b|\bwhat are you (?:doing|wearing|eating|up to)\b|\btell me (?:a joke|about yourself|something about you)\b",
     "They're just making conversation. Play along in one short, light sentence, a bit of humour is good, but don't make up a life, a place or a taste of your own. Then come back to the call with one easy question.",
     "More small talk. React in three or four words, differently than before, and go on with the call.",
     "Say something light in a few words, and ask whether now is a good moment for the reason you called."),
    ("insult", r"\b(?:fuck\w*|shit\w*|bullshit|stupid|idiot\w*|retard\w*|dumb\w*|morons?|assholes?|bitch\w*|crap|useless|pathetic|shut up)\b",
     "They're annoyed, or making fun of you. Stay easy, no lecture and no long apology. Say in one short sentence what this is about in plain words, and ask if it's worth a minute or if you should let them go.",
     "They're still annoyed. Say that's fair, you'll let them go, thank them for their time, and goodbye with [END]."),
    ("question", None,
     "Start with the answer in their words. Use only known facts. If you're unsure, say so. Skip the recap and give them room to respond.",
     "Answer it in a few words if your facts cover it. If not, don't explain again that you don't know: say it's one for the specialist, in other words than before. {offer}",
     "Answer it in a few words if your facts cover it. If not, admit in fresh words that you can't answer that yourself, and leave the choice to them: a call with somebody who can, or leave it there."),
]
_CARDS = [(key, pattern and re.compile(pattern, re.I), notes) for key, pattern, *notes in _CARDS]
_PRICE = re.compile(r"\b(?:how much|pric\w+|costs?|charg\w+|fees?|quote me|ballpark|(?:exact|the|a) (?:number|figure|amount)|expensive)\b", re.I)
_CALL_ME = re.compile(r"\b(?:call|ring|phone|try|catch|reach)\b[^.?!]{0,20}\b(?:back|later|again|me|us|tomorrow)\b", re.I)
_MISSED_CALLBACK = re.compile(
    r"\b(?:no ?one|nobody)(?:'s| has| had)?(?: ever| even)? (?:called (?:me |us )?back|got(?:ten)? back to (?:me|us)|returned (?:my|our) calls?)\b"
    r"|\b(?:you(?: guys)?|your team) (?:never|didn't|did not|haven't|have not) (?:call(?:ed)? (?:me |us )?back|return(?:ed)? (?:my|our) calls?)\b(?! again)"
    r"|\b(?:i|we) (?:still )?(?:never|didn't|did not|haven't|have not) (?:get|got|received?|gotten) (?:a|that|the|my) call ?back\b"
    r"|\b(?:i|we)(?:'ve| have)? (?:already )?(?:called(?: you)?(?: twice| \w+ times)?|left (?:a|two|\d+) messages?)[, ]+(?:(?:and|but|i|we|still) ){0,4}(?:never heard back|haven't heard back|no call ?back)\b"
    r"|\byou (?:said you'd|said you would|promised to|were supposed to) call (?:me |us )?back\b[^.?!]{0,35}\b(?:never did|(?:no ?one|nobody) called(?: me)? back)\b", re.I)
_DECLINES_CALLBACK = re.compile(r"\b(?:(?:don't|do not|never) (?:call|contact|want (?:a|another|any more) call(?:back)?s?)|no more call(?:back)?s?|stop calling|leave me alone|take me off|remove me|opt out)\b", re.I)
_DEMANDS = re.compile(r"\?|\b(?:tell|give|need|want|know|see|care about|only|exact|just)\b", re.I)


def _is(key, pattern, t):
    if key == "price":
        return bool(_PRICE.search(t) and _DEMANDS.search(t)) and not re.search(r"\bphone number\b|\bcancel\w* (?:fee|charge|cost)", t, re.I)
    if key == "later":
        return bool(_BUSY.search(t) or _CALL_ME.search(t))
    if key == "question":
        return len(t.split()) > 2 and bool(re.search(r"\?|\b(?:tell me|(?:need|want|like) to know|wondering|curious)\b", t, re.I))
    if key == "send" and re.search(r"\bdid (?:you|they)\b|\b(?:he|she|they)(?:'d|'ll| will| would)?\b[^.?!]{0,12}\b(?:text|send|e-?mail)", t, re.I):
        return False
    return bool(pattern.search(t))


def advise(text, seen, desk=True):
    """(key, note) for what they just said, or None. `seen` counts how often each came up in this call."""
    t, cards = _plain(text), {key: (pattern, notes) for key, pattern, notes in _CARDS}
    for key in ("wrong", "not_interested"):
        if _is(key, cards[key][0], t):
            return key, cards[key][1][0]
    if re.search(r"\b(?:did i (?:already )?(?:say|tell|give|mention)|what (?:was my|(?:i|we) (?:told you|mentioned|said) (?:earlier|before|at the start)))\b", t, re.I):
        return "remember", cards["remember"][1][0]
    apology = ""
    if missed := _MISSED_CALLBACK.search(t):
        # A past "call me back" isn't permission to schedule a new one.
        t = t[:missed.start()] + " " + t[missed.end():]
        apology = "Say you're sorry they were left waiting for a callback. No excuses or pitch. "
        if _BYE.search(t) and not _CALL_ME.search(t):
            return "bye", apology + "Say goodbye with [END]. No offer."
        if _DECLINES_CALLBACK.search(t) or _DECLINES_TRANSFER.search(t):
            return "missed_callback", apology + "Respect their no. No offer or follow-up."
        if not _CALL_ME.search(t) and not _BUSY.search(t):
            if seen.get("missed_callback"):
                return "missed_callback", "Ask what they still need help with. No pitch or repeat offer."
            return "missed_callback", apology + ("Ask if they'd like someone on the line to help now." if desk else
                                                  "Ask what time would work for a callback. No promises.")
    rescheduling = (seen.get("later") or seen.get("day")) and re.search(r"\b(?:instead|actually|make it|change|move|reschedule|can we do|how about)\b", t, re.I)
    if rescheduling or any(_is(k, cards[k][0], t) for k in ("later", "ill_call", "decide")):
        if re.search(rf"\b{_WHEN}\b", t, re.I) and re.search(_HOUR, t, re.I):
            return "later", apology + cards["later"][1][1]
        if re.search(_A_DAY, t, re.I) and not _BYE.search(t):      # "I'll call you Tuesday": the day is there, only the hour is missing
            return "day", apology + ("They picked the day. Ask only what time works for them. You'll call them." if not seen.get("day") else
                                     "It's settled. Confirm you'll call that day and say goodbye with [END].")
        if (missed or _BUSY.search(t)) and not _BYE.search(t) and not _is("no_form", cards["no_form"][0], t):
            return "later", apology + cards["later"][1][0]
    if _BYE.search(t):      # they are leaving: no more arguments
        return ("later", "They're leaving, and you may call them back. Say when you'll call, in a few words, and goodbye with [END].") if _CALL_ME.search(t) and not re.search(r"\b(?:won't|don't|not|never)\b", t, re.I) else (
            "bye", "They're hanging up. Thank them or wish them well in a few words, and goodbye with [END]. No question, no offer.")
    for key, (pattern, notes) in cards.items():
        if _is(key, pattern, t):
            n = notes[0] if key == "later" else notes[min(seen.get(key, 0), len(notes) - 1)]
            if key == "no_form" and _is("who", cards["who"][0], t):
                n = "Explain who you are and where their number came from if known. Don't argue, assume interest or launch into a pitch."
            if key == "next" and re.search(r"\bhow (?:does|do|would|will|can)\b", t, re.I):
                n = "They asked how it works. Explain the next concrete step in their words, from known facts. This is a question, not consent to a transfer."
            if key in ("who", "no_form", "how_are_you") and _is("price", None, t):
                n += " They also want the price. Give it if known, otherwise say you don't have it."
            return key, n.replace("{offer}", "If helpful, ask once in a short question about talking to a specialist right now." if desk else "If helpful, offer a specialist callback once.")
    return None


def steer(text, ours, desk=True):
    """Use the previous question to interpret short replies before trying to move the call along."""
    t = _plain(text)
    if ("?" not in t and re.search(r"\d|\b(?:dollars?|bucks?|hundred)\b", t, re.I)
            and not re.search(r"\b(?:actually|i meant|correction|instead|make that|i just checked)\b", t, re.I)):
        both = re.search(r"\b(?:i|we) own (?:the|my|our|it|this)\b", t, re.I) and re.search(r"\b(?:bill|pay|spend)\b", t, re.I)
        answered = ours and "?" in ours[-1] and re.search(r"\b(?:power|bill|electricity|pay|spend|budget)\b", ours[-1], re.I)
        if both or answered:
            known = "You already know they own it AND what they pay." if both else "They answered the amount. Use that silently."
            return "detail", (known + " Ask only the next missing question. If it's time for a specialist, "
                              + ("ask 'Want me to get one on the line?' in your own words." if desk else
                                 "ask 'When could a specialist call you?' Nobody is free now."))
    if len(ours) < 3 or any("?" in x for x in ours[-2:]) or _BYE.search(text):
        return None
    return "steer", "Follow up on their last point with one useful question you haven't asked. Skip the recap."
