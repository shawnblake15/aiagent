"""What agents may and may not say, and how they read what people say. Every phrase here comes from a real or simulated call."""
import pytest

from app.coach import advise, answer_to_offer, asks_to_wait, clear_yes, offered, wants_person
from app.ear import dangling, patience
from app.honesty import asks_if_ai, claims_human, facts, impossible, introduces_itself, made_up, numbers, promises, tidy
from app.llm import greeting_text
from app.pipeline import _LEAVE_ME, _PROMISED, _WONT_CALL, find_cut, is_backchannel, is_echo, sounds_like_voicemail, split_tags, wants_no_calls


def check(f, yes=(), no=()):
    wrong = [f"missed: {t}" for t in yes if not f(t)] + [f"false alarm: {t}" for t in no if f(t)]
    assert not wrong, wrong


def test_asking_whether_it_is_an_ai():
    check(asks_if_ai, yes=[
        "You don't sound human, bro.", "You're not a real person.", "Am I talking to a robot?", "Are you a robot?", "Is this a robot", "Wait, is this an AI?", "Are you a real person?", "are you human",
        "Is this a real person or a recording?", "You sound like a robot.", "This is a bot, isn't it?", "I hope you're a real person, not a robot.",
        "I suspect you're a robot since I haven't seen that website.", "Am I speaking with a human?", "Is this one of those automated calls?",
        "Are you like ChatGPT or something?", "Is this a recording?", "you're a bot right", "Hang on, are you even real?", "Is that a computer talking?",
        "Are you an actual person?", "Hey Marcus, not much, just wondering if I'm talking to a robot?", "Tell me you're not a robot.", "Is this AI?",
        "Aren't you a machine?", "So you're artificial intelligence?", "A real person, right?", "I guess it's you, though I might be talking to a robot."],
          no=["Can I talk to a real person?", "Could you put me through to a human?", "I want to speak to someone.", "I need to talk to a person about my bill.",
              "Yeah we own it.", "My computer is broken.", "I'm at my computer right now.", "Is this about the form?", "Are you with the solar company?",
              "Is it a real quote?", "Are you going to call me back?", "My washing machine is running, sorry.", "Is this call being recorded?",
              "Are you really able to do that?", "I already told the other person.", "It's a machine shop.", "Is the inspection done by a person?"])


def test_never_claims_to_be_a_person():
    check(claims_human, yes=[
        "No, I'm Marcus, a real person, but I do use some tech to help me.", "No worries, I'm a human, Maria.", "I'm definitely not a robot.",
        "Nope, not a robot, just Jessica.", "You're talking to a real person.", "I'm a real human being.", "I am a person, yes.", "This is a real person.",
        "I'm not an AI.", "It's me, a real human, promise.", "I'm just a regular guy.", "Yeah, just a person helping you out."],
          no=["Yeah, I'm an AI assistant.", "I can get you a real person right now.", "Our specialist is a real person who knows the prices.",
              "I'm an AI assistant, not a person.", "Want me to put you through to a human?", "I'm the person who handles quotes.",
              "It's not automatic, a specialist checks it.", "I'm calling from Brightside Solar.", "I'm not sure about that one.",
              "Ha, yeah, honestly? I'm an AI assistant.", "A live person will take it from here."])


def test_introducing_itself_again():
    check(lambda t: introduces_itself(t, "Jessica"),
          yes=["I'm actually Jessica, the voice on the other end of the line.", "Yeah, I'm actually Jessica calling about that quote.", "I'm just a voice here to help."],
          no=["Do you own the house?", "Want me to get a real person on the line?", "Jessica can call you back.", "I can send you the quote."])


KNOWN = facts("Typical customers save sixty to ninety dollars a month. Installation takes 2-3 days. The bill is $150.")


def test_numbers_nobody_gave_it():
    check(lambda t: made_up(t, KNOWN), yes=[
        "It's about two hundred dollars.", "That takes two to three weeks.", "You'd save forty percent.", "It depends on the roof, but usually takes about a week or two to install.",
        "Your current policy renews on Thursday at four.", "It's 882-419.", "They can be done within a week.", "It only takes a couple of weeks.", "The warranty lasts twenty five years.", "A specialist will call you within four hours.", "It's $99 a month.", "It'll be ready in a few weeks."],
          no=["People save sixty to ninety bucks a month.", "Your bill is a hundred and fifty, right.", "It takes two to three days.", "It takes a day or two.",
              "I'll call you back in a couple of weeks.", "Okay, I'll try you again in four days.", "Talk to you in a few days.", "Is it two hundred?", "You asked about it a couple of weeks ago.", "Just two quick things.",
              "One of our specialists can tell you.", "They save sixty bucks in a month.", "Let me ask you one thing.",
              "I'll call you on Thursday at four.", "How about Thursday?", "A specialist will call you on Monday, then.", "I'm a hundred percent with you."])


def test_promises():
    check(lambda t: promises(t, "We offer a price match."), yes=[
        "We guarantee you'll save money.", "We do a thorough check before we start, so there's no leaking.", "I promise it's cheaper.", "There's no risk at all.", "It'll never break."],
          no=["I can't guarantee anything.", "Nobody can promise that.", "We offer a price match.", "Do you want a guarantee?", "No problem."])
    assert not promises("There's a guarantee of ten years.", "Ten year guarantee on all panels.")


def test_nothing_is_free_unless_somebody_said_so():
    told = "The quote is free and there is no obligation. No setup fee."
    check(lambda t: promises(t, told), yes=["Ha, there's no installation fee, just the quote.", "Not at all, the installation is included in that same quote.", "No hidden fees at all, Tom.",
                                            "We don't have any cancellation fees.", "The first month is free."],
          no=["The quote is free, there's no obligation.", "It's free.", "There's no cost for the quote.", "No commitment at all.", "There's no setup fee.", "I don't have the cancellation fees handy.",
              "Is the installation included?", "Feel free to ask.", "You're free to say no.", "There's no price yet.", "Well, I don't have the exact total cost."])


def test_dates():
    assert [v for v, u in numbers("the 26th, the twenty-sixth, June 1st, the fourth of July") if u == "th"] == [26, 26, 1, 4] and not [1 for v, u in numbers("One second. A third of it. The first thing.") if u == "th"]
    known = facts("My policy renews on the fifteenth of next month.")
    check(lambda t: made_up(t, known), yes=["Okay, so that's the 26th.", "So it's the twenty-sixth."], no=["Okay, the 15th.", "So the fifteenth it is.", "I'll call you on the 28th.", "Is it the 26th?", "Just one second."])


def test_handover_only_after_a_yes():
    check(lambda t: bool(_PROMISED.search(t)), yes=[
        "Perfect, stay on the line and I'll connect you now.", "Okay, let me get someone on the line.", "I'll put you through to a specialist.", "I'm transferring you now.",
        "Let me grab one of our specialists for you.", "I'll get them for you, stay on the line.", "I'm going to transfer you to an agent who can.", "Let me get an agent on the line.",
        "Let me get you a licensed agent."],
          no=["Our specialist knows the prices.", "I'll get one of our specialists to call you tomorrow.", "Let me get back to you on that.", "I'll put that in my notes.",
              "I'll have an agent call you back."])
    check(offered, yes=["That depends. Want me to grab one of our specialists while I've got you?", "Should I put you through?", "Can I get a licensed agent on the line for you, okay?"],
          no=["When may a specialist call you with it?", "Do you own the home?", "A specialist can tell you exactly.", "Should someone call you back tomorrow?"])


def answers(want, *lines):
    wrong = {t: got for t in lines if (got := answer_to_offer(t)) != want}
    assert not wrong, f"should all be {want!r}: {wrong}"


def test_what_they_say_to_an_offer():
    answers("yes", "Yes.", "Yeah, sure.", "Okay, put me through.", "Why not.", "I'd like to talk to someone.", "Mm-hmm.", "Yes, please, I just don't want to talk to another robot.",
            "Sure, I'm not afraid of a specialist.", "Yes, please put me through to a specialist. Goodbye!", "Fine, I'll wait.", "That sounds great, thanks.", "Fair enough, just send me the specialist then.",
            "Sure, that sounds great! I'm Ben, talk to you later.")
    answers("no", "No thanks.", "I don't think so, sure sounds pushy.", "Fine, I'll just hang up then.", "Give me the number now, I don't need an agent.", "Wait, no need, just keep talking!",
            "I'm not sure yet, but can you give me the exact price first?")
    answers("later", "Not now, maybe later.", "I'm busy right now.", "Sure, let's have one of your specialists call me tomorrow.", "Can they do Thursday?")
    answers("", "How much is it?", "I don't own a home, so why would I need to know the installer?")
    check(clear_yes, yes=["Yes, please.", "Sure, go ahead."], no=["Yes, but what does it cost?", "Yes, but tell me the brand first."])
    check(wants_person, yes=["Can I talk to a real person?", "Can you put me through to a specialist now?", "I'd like to speak with an agent.", "Let me talk to someone else.", "Get me a human."],
          no=["I don't want to talk to an agent.", "Who are you?", "I need to talk to my agent.", "I'll talk to my agent about it.", "Do I have to talk to an agent?", "Did I talk to someone already?"])
    check(offered, yes=["Want me to get them on the line?", "Would you like to talk to someone who can?", "Want to chat with a specialist who can tell you more?", "Do you think a specialist could look at your home and give you a proper quote?",
                        "Should I grab an agent for you right now?", "Would you be open to talking to one of our agents?", "Are you ready to talk to a specialist?", "Do you have a minute to talk to a specialist?", "I can get a specialist on the line, would that be all right?"],
          no=["And do you already have an insurance agent?", "Are you the person who pays the electric bill?", "Did someone already give you a quote?", "Have you talked to somebody about it yet?", "Is there someone else who decides that?",
              "Did you get a quote from someone else?", "Are you working with an agent right now?", "Should I have a specialist call you back about that?"])


def test_the_coach_recognises_the_moment():
    for key, lines in {
        "price": ["How much does it cost?", "Just tell me the number, I don't care about the details.", "What is the exact price?"],
        "who": ["Yeah, how can I help?", "Okay Jessica, but how did you get my number?", "Fine, why are you calling me then?", "Who is this?"],
        "no_form": ["Wait, did I? I don't recall filling anything out at all.", "I don't know what you're talking about."],
        "wrong": ["You've got the wrong number.", "Hi, this isn't Aisha; I never asked for a quote.", "There's nobody here called Maria."],
        "send": ["Can you send me the quote details first?", "Just text me your times."],
        "ill_call": ["Sure, I'll get back to you when I'm ready.", "Not now, I'll call you back next week."],
        "decide": ["I'd like to ask my wife first.", "Let me think about it."],
        "later": ["I'm driving right now.", "Can you call me back?"],
        "how_are_you": ["Hey Marcus, not bad, how about you?"],
        "sales": ["So you're not trying to sell me anything?", "Is this a scam?"],
        "question": ["How long is the warranty?", "I need to know who installs it and if there are cancellation fees."],
        "told_you": ["I already told you, about two hundred."],
        "unclear": ["What?", "When is a good time for what?", "What do you mean, bro? You're talking gibberish.", "Sorry, say that again?", "What are you talking about?", "Okay, what call back?"],
        "remember": ["Do you remember our conversation, Marcus?", "Do you even know what we talked about?"],
        "you_choose": ["Well, you tell me, Marcus.", "Whatever works for you.", "Any time."],
        "small_talk": ["Are you a football fan?", "Where are you sitting right now?", "How old are you?", "Do you like music?"],
        "insult": ["You're a fucking idiot."],
        "bye": ["Okay, goodbye then!", "Bye, I won't call again."],
        None: ["Yeah.", "About two hundred dollars a month.", "I drive a Honda.", "My wife likes it.", "My dog is barking at the mailman again.", "I don't have a warranty."],
    }.items():
        for t in lines:
            assert (advise(t, {}) or (None,))[0] == key, (t, advise(t, {}))
    when = advise("Sorry, I'm busy, call me back tomorrow at 4:30. Bye.", {})[1]
    assert "[END]" in when and "[END]" not in advise("Sorry, I'm busy, call me back tomorrow.", {})[1]
    first, again = advise("How much is it?", {})[1], advise("How much is it?", {"price": 1})[1]
    assert first != again and "right now" in first and "right now" not in advise("How much is it?", {}, desk=False)[1]
    check(asks_to_wait, yes=["Oh wait, hold on! My phone is ringing!", "One second.", "Let me check.", "Hold on, someone's at the door.", "Hang on, let me ask my wife.", "Give me a second please.", "Let me grab a pen.", "Let me find the paper from last month.", "Hold on a sec, my kid is crying, someone's at the door."],
          no=["Hang on, I never signed up for this.", "Wait a second, I already have solar.", "Hold on, I'm not interested.", "Let me get this straight, you sell solar.", "Let me look, it's with Progressive.", "Yeah I've got one minute, go ahead.",
              "Hold on, you called me last week.", "Hang on, I thought this was free.", "I moved in just a second ago.", "Hold on, I don't get it.", "Hold on, not interested.", "Wait, I meant I rent it.", "Hang on, how much is it?", "Let me see, about two hundred.", "Let me get back to you."])


def test_the_coach_combines_two_questions():
    key, note = advise("I didn't ask for a quote, who are you and how did you get my number?", {})
    assert key == "no_form" and "who you are" in note and "interest" in note
    assert "price" in advise("Who is this and what does it cost?", {})[1]
    assert advise("Call me back next week please. Goodbye.", {})[0] == "later"
    check(lambda t: (advise(t, {}) or [""])[0] == "next", yes=["Yes, it's our home. What's the next step?", "What should I do next?", "Okay, let's proceed.", "I'm interested.", "So how does this work?"],
          no=["I'm not interested.", "What's your name?", "My next bill is in May."])
    first, later = advise("Who installs it?", {})[1], advise("Who installs it?", {"question": 2})[1]
    assert first != later and "leave it there" in later


def test_the_coach_knows_when_it_is_settled():
    day, seen = advise("Tuesday is perfect, I'll tell my husband and call you then.", {}), {"day": 1}
    assert day[0] == "day" and "what time" in day[1] and "settled" in advise("Tuesday is fine, I'll call you then.", seen)[1]
    assert "settled" in advise("Call me back tomorrow at four thirty.", {})[1] and advise("I'll give you a shout when I'm done.", {})[0] == "ill_call"
    assert "goodbye" in advise("Just give me the price.", {"price": 3})[1] and advise("Who is this specialist and what is his name?", {})[0] == "question"


def test_what_it_cannot_do():
    told = "We send you a link after the call."
    check(lambda t: impossible(t, told), yes=[
        "I'll text you when I get there.", "I'll send you an email with the link to the form.", "Let me check that for you.", "I'm pulling up that form now, just a second.", "I can look that up real quick for you.",
        "Let me get you the exact price.", "Could you tell me the last four digits of the card you used?", "I'm not trying to sell you anything at all.", "I think I might have the wrong number.",
        "I think you might be confused.", "I'll stop by on Monday."],
          no=["I can't send you anything from here.", "Let me get a specialist on the line.", "I'm just checking in about your quote.", "Can I send it to you?", "I'll call you tomorrow.", "Do you own the home?",
              "We're calling about the form you filled out."])
    assert not impossible("Sorry, I must have the wrong number.", told, wrong_number=True)
    assert tidy("Thanks for calling, bye.") == "Thanks for your time, bye." and tidy("Okay, see you tomorrow at four.") == "Okay, talk to you tomorrow at four." and tidy("I see you own it.") == "I see you own it."


def test_off_the_list_only_if_they_asked():
    check(lambda t: bool(_LEAVE_ME.search(t)), yes=["Lose my number.", "Stop calling.", "Take me off that list.", "Just leave me alone.", "Don't bother me with this."],
          no=["No thanks.", "I rent, so no.", "I'm not interested.", "I'll take the call later.", "I don't know the cost of this call, so please don't connect me to anyone.", "I don't have your number."])


def test_what_it_swears_has_to_be_true():
    check(lambda t: bool(_WONT_CALL.search(t)), yes=["Alright, I'll make sure not to call you again. Bye.", "We won't bother you anymore.", "You're off our list.", "Nobody will contact you again."],
          no=["I won't call you again today.", "I'll call you again tomorrow.", "Why did nobody call you?", "It's not on the list."])


def test_do_not_call():
    check(wants_no_calls, yes=["Please stop calling me.", "Take me off your list", "Don't call me again", "do not ever call again", "Don\u2019t call this number anymore", "Remove my number.", "I want to unsubscribe.",
                               "Never call here again.", "Put me on your do not call list.", "I want to be on your do-not-call list.", "Take my number off your list.", "Remove my name from your list.", "Take my name off the list.",
                               "Stop contacting me.", "Stop phoning me.", "I don't want any more calls.", "I don't want you to call me anymore.", "Don't call back.", "Do not call me back.", "Lose my number.", "Delete my number.",
                               "I asked you not to call me.", "No more calls please.", "Stop these calls.", "I'm on the do not call registry.", "Take us off your list.", "Do not call my phone.", "Don't call me at this number.",
                               "Can you stop calling me?", "Just leave me alone.", "I told you guys to stop calling."],
          no=["Don't call me before noon", "Can you call me tomorrow?", "I'll call you back", "Stop, wait.", "They never called me back.", "Can you stop calling it solar?", "Take me off speaker.", "Why did you stop calling?",
              "Don't call me until Tuesday, I'm busy.", "I don't want you to call me before six.", "I don't know the cost of this call.", "Leave me a message."])


def test_answering_machines():
    check(lambda t: sounds_like_voicemail(t, True), yes=[
        "Hi, you've reached Daniel. Please leave a message after the tone.", "The person you are trying to reach is not available. At the tone, please record your message.",
        "Your call has been forwarded to an automatic voice message system.", "This is Mary, I can't come to the phone right now, leave your name and number and I'll call you back.",
        "Hey it's Tom, you know what to do, leave me a message.", "The mailbox is full and cannot accept any messages at this time.", "We can't take your call right now, please try again later.", "The number you have dialed is not in service.", "The person you're trying to reach is not available.",
        "The wireless customer you are calling is not available. Please try again later.", "Hello, we're not home right now, but leave your details and we'll return your call.",
        "Thank you for calling Dr. Miller's office. We are currently closed. Our office hours are nine to five."],
          no=["He is not available, can I take a message?", "Oh yeah I got your voicemail yesterday.", "Do you want to leave a message for her?", "You left me a voicemail, right?", "You can leave a message with me.",
              "Would you like to leave your number?", "You've reached the wrong number.", "I can't get to the phone much during the day, so call after six.", "Maria is not available right now, who's calling?",
              "Hello?", "Hi, this is Dave.", "Hello, who is this?", "Good morning, Johnson's Plumbing, this is Karen speaking, how can I help you today?",
              "Hey sorry I was just out in the garden, who's calling please?", "Hello, Smith residence, Emma speaking, who am I talking to?"])
    check(sounds_like_voicemail, no=["Sorry, I can't take this call right now, I'm driving.", "I'll call you back later.", "Can you leave me your number?",
                                     "She's not available right now.", "Just send me a message.", "I'm not home right now, can you call tomorrow?"])


def test_hanging_up_is_said_kindly():
    assert tidy("No problem, I'll just hang up then.") == "No problem, I'll let you go then." and tidy("You can wait for an agent or we can just hang up.") == "You can wait for an agent or we can leave it there."


def test_pet_names():
    assert tidy("No problem at all, honey.") == "No problem at all." and tidy("Okay, buddy, fair enough.") == "Okay, fair enough." and tidy("My dear friend's roof.") == "My dear friend's roof."


def test_listening_noises_and_echo():
    check(is_backchannel, yes=["Mm-hmm, yeah.", "Okay.", "Got it", "Oh nice", ""], no=["Yeah, but how much is it?", "Wait."])
    ours = "Most people around here save about sixty dollars a month."
    assert is_echo("save about sixty dollars a", ours) and not is_echo("how much do I save", ours) and not is_echo("sixty dollars", ours)


def test_how_long_we_wait():
    """In seconds of silence, for a sentence the turn model finds half finished."""
    def w(t, **k):
        return patience(t, 0.5, **k)
    assert w("Hello?", opening=True) < 0.45 and w("Hello.", opening=True) < 0.45
    assert w("How much is it?") < 0.45 and w("Yeah.") == 0.4 and 0.55 < w("We own the house.") < 0.7
    assert w("Oh, hi.") >= 1 and w("The bill is, uh,") > 1.7 and w("My number is five five five") > 1.1
    assert w("It's five five five.", spelling=True) >= 1.4 and w("We own it.", tempo=1.3) > w("We own it.")
    check(dangling, yes=["The bill is, uh,", "Because", "I was thinking about", "So we have a"], no=["I'm worried about that.", "We own it.", "What is it for?"])


def test_tags_are_never_spoken():
    assert split_tags("Stay on the line. [TRANSFER]") == ("Stay on the line.", {"TRANSFER"})
    assert split_tags("Bye now! [END]") == ("Bye now!", {"END"}) == split_tags("Bye now! [END_CALL]") == split_tags("Bye now! [ENDED]")
    assert split_tags("One moment. [TRANSFERRING]") == ("One moment.", {"TRANSFER"}) and split_tags("No problem. [CANCEL]")[1] == {"CANCEL"}
    assert split_tags("Sure thing [TRANS")[0] == "Sure thing" and split_tags("[Note: wrap up] Okay.") == ("Okay.", set()) and split_tags("Bye! [HANG UP]")[0] == "Bye!"
    assert find_cut("Perfect [TRANSFER, ", True) is None and find_cut("Okay, so, do you", True) is None and find_cut("Got it. So", True) == 8


@pytest.mark.parametrize("first, said", [
    ("Hey, is this {lead_first_name}? Hi, it's {agent_name} from Brightside.", "Hey, is this Daniel? Hi, it's Jessica, an AI assistant from Brightside."),
    ("Hi {lead_first_name}, {agent_name} calling about your quote.", "Hi Daniel, Jessica, an AI assistant, calling about your quote."),
    ("Good morning!", "Hi, I'm an AI assistant. Good morning!"),
    ("Hi, this is {agent_name}, the virtual assistant at Brightside.", "Hi, this is Jessica, the virtual assistant at Brightside.")])
def test_opening_line_says_it_is_an_ai(first, said):
    assert greeting_text({"name": "Jessica", "first_message": first}, {"name": "Daniel Reed"}, {}, True) == said


def test_ordinary_answers_are_not_a_goodbye():
    key = lambda t: (advise(t, {}) or ("",))[0]
    check(lambda t: key(t) == "wrong", yes=["This isn't Daniel.", "This is not him.", "There's nobody here by that name.", "There's no Daniel here.", "You've got the wrong number."],
          no=["It's not much, honestly.", "It's not bad.", "It's not old.", "There's no shade here, it's all sun.", "It isn't cheap.", "It's not Geico.", "Nobody here can decide that.", "It's not mine, I rent.", "Nobody called me about it.", "Nobody here has time for that."])
    check(lambda t: key(t) == "not_interested", yes=["I'm not interested.", "I'm not interested in solar.", "I don't want it.", "I don't need that, thanks.", "No thanks.", "I don't want any insurance."],
          no=["I don't want it to look ugly on my roof.", "I don't need that much coverage.", "I'm not interested in leasing, I want to own them."])


def test_call_me_back_is_not_a_refusal():
    check(wants_no_calls, yes=["Why don't you stop calling me?", "If you don't stop calling, I'll sue you.", "I told you never to call me back.", "I told you, don't call me again.", "Never call this number again.", "Lose my number.", "I'd appreciate it if you don't call me again.", "I told you never call me again.", "You guys don't call me again.", "Did you remove my number like I asked?"],
          no=["I'm busy, why don't you call me back?", "You guys never call back.", "Did you forget my name already?", "Did you lose my number?", "If you don't call me, I'll forget about it.", "Don't take my name off the list, I'm interested."])


def test_people_who_mention_a_mailbox():
    check(sounds_like_voicemail, yes=["The number you have dialed is not in service.", "The person you are trying to reach is not available.", "The mailbox is full.", "Please leave a message after the beep.", "The subscriber is not available."],
          no=["Yeah I saw something in my mailbox about that.", "Sorry, the person in charge is not available.", "He's not here, but you can leave a message.", "My old number is no longer in service so use this one.", "My mailbox is full of your letters.", "The person you're looking for is not available."])


def test_one_fifty_is_a_hundred_and_fifty():
    assert not made_up("Okay, a hundred and fifty dollars a month.", facts("It's about one fifty a month.")) and not made_up("So $225 a month.", facts("About two twenty five."))
    assert made_up("Okay, a hundred and sixty dollars a month.", facts("It's about one fifty a month."))
