"""A busy floor without the models, for building and testing the dashboard. The server and the call centre are the real ones,
but the calls are scripted conversations played in real time, and the voices only mumble.

    python tests/demo_floor.py [port] [--calls N] [--specialists] [--fast]

port            default 8100; people who log in use the next one, over HTTPS
--calls N       lines the practice campaign keeps busy (default 10)
--specialists   Nino and Giorgi are at their desks and answer handovers; without it, pick up yourself in the dashboard
--fast          conversations run at five times the speed

Everything is made up and kept in a temporary folder that the next run deletes (set AIAGENT_DATA to keep it).
"""
import argparse
import asyncio
import contextlib
import datetime as dt
import json
import os
import random
import re
import shutil
import sys
import tempfile
import time
from collections import defaultdict, deque, namedtuple
from functools import lru_cache
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
SPEED = 1
PASSWORD = "demo1234"

# ---------------------------------------------------------------------------- what is said
# ## name, whose script, how often     C customer (C! cuts in)   A agent, "|" is where they cut in   H the person who took over
# V an answering machine   ~ seconds of silence   ! a flag   > what happens   -- section: bridged, missed (nobody picked up), holding
# [score stage upset] note: what live scoring makes of the call after that line
# = outcome | score | summary | facts | objections | next step | callback in their words | when (+days or a weekday)
TALK = """
## keen Jessica 3
C Oh hi, yeah. I did fill that out, I think last week. [48 discovery] Filled in the form last week
A Perfect. Quick one so I don't waste your time: do you own the place, or are you renting?
C We own it. And the power bill is like a hundred and fifty a month in summer, it's kind of crazy. [66 interested] Owns the home, pays $150 a month in summer
A Oof, yeah, that's a lot. Is that mostly the AC, or is something else running all day?
C Pretty much the AC. And the pool pump, I guess. So what would I actually save? [74 interested] Has a pool pump, asking about savings
A Well, typical customers save, um, sixty to ninety dollars a month. The exact number depends on your roof, and that's what our specialists work out with you.
C Okay, that's more than I thought. So what's the next step? [84 ready_for_specialist] Asking for the next step
A Honestly, the easiest thing is to talk to one of our specialists while I've got you. They can look at your roof and give you a real number. Want me to put you through?
C Yeah, sure, if they're free right now. [92 ready_for_specialist] Agreed to talk to a specialist now
A Okay, stay on the line, I'll get them for you.
> transfer
-- bridged
H Hi {first}, this is {rep}. I've got your details right here. So it's about that summer bill, right?
C Hi! Yes, exactly. We're at about a hundred and fifty a month.
H Okay. And the roof, which way does it face? And how old is it, roughly?
C Mostly south, I think. We had it redone about ten years ago.
H That's actually ideal. I'd like to send someone by to measure it. It takes twenty minutes and it's free.
C That works. Could we do Thursday? Thursday morning?
H Thursday at ten thirty is open. I'll put you down for that, and you'll get a text to confirm.
C Perfect, thank you so much. [96 closing] Booked a roof visit for Thursday at 10:30
= interested | 96 | {first} owns the home and pays about $150 a month in summer. {rep} booked a free roof visit for Thursday at 10:30. | Owns the home; Bill about $150 a month in summer; Roof faces south, ten years old; Has a pool pump | | Send the text that confirms the roof visit | Thursday at ten thirty | Thu 10:30
-- missed
C Oh, no worries. Um, tomorrow after five would be good. [88 closing] Wants a call tomorrow after five
A Tomorrow after five, you got it. They'll call you on this number. Thanks for your patience, {first}, and have a great day!
C You too, bye.
= callback | 88 | {first} owns the home, pays about $150 a month and was ready to talk to a specialist, but nobody was free. Asked for a call tomorrow after five. | Owns the home; Bill about $150 a month in summer; Has a pool pump | | A specialist should call tomorrow after 5 PM | tomorrow after five | +1 17:00

## price Jessica 2
C Yeah, I remember. But honestly, everybody tells me solar is way too expensive. [38 objection] Thinks solar is too expensive
A I hear that a lot. Can I ask what you're paying for power right now, roughly?
C Around a hundred and twenty a month. And it goes up every single year. [50 discovery] Pays $120 a month, and it keeps going up
A Right, that's the thing. Typical customers save sixty to ninety dollars a month, and the quote itself is free, so there's really no | obligation at all.
C! Okay, but what does the whole thing cost? That's what nobody ever tells you. [56 objection] Wants the full price, not only the savings
A Fair question. I don't have the exact price for your house, and I don't want to make one up. The specialist can give you the full number, in writing.
C In writing. Okay. And is there a deposit or anything like that? [62 interested] Asking about a deposit
A Not for the quote, no. That one's free.
C And what if I sell the house in a few years? [64 interested] Might sell the house in a few years
A That comes up a lot, actually. The specialist can walk you through what happens to the panels when you move. Should I get them on the line for you?
C Not right now, I'm in the middle of making dinner. Could they just call me Monday afternoon? [70 closing] Busy now, wants a call on Monday afternoon
A Of course. Is around two okay?
C Two is good. [72 closing] Call back on Monday at two
A Great, I'll put that down. Enjoy your dinner, {first}. Bye!
= callback | 72 | {first} pays about $120 a month and worries about the full price. Wants it in writing before deciding anything. Asked for a call on Monday at two. | Bill about $120 a month, rising; May sell the house in a few years | Price: wants the full cost in writing; What happens to the panels when the house is sold | Call with the full price on Monday at 2 PM | Monday at two | Mon 14:00

## callback Jessica 2
C Hey, uh, yeah, hi. Listen, I'm at work and I'm about to walk into a meeting. [52 opening] At work, about to go into a meeting
A Oh, sorry, I'll be super quick. When's a better time to catch you?
C Could you call me tomorrow? Like four thirty? [66 closing] Wants a call tomorrow at 4:30
A Yeah, no problem at all. Tomorrow at four thirty. Is this still the best number for you?
C Yeah, this one's fine. Oh, and my partner will be home then too, so we can both listen in. [70 closing] Both will be home tomorrow at 4:30
A Oh, perfect, that helps a lot. So I'll talk to you both tomorrow at four thirty.
C Okay, great. Thanks, bye!
A Good luck with the meeting. Bye!
= callback | 70 | {first} was on the way into a meeting but still wants the quote. Asked for a call tomorrow at 4:30 PM, when both of them are home. | Decides together with a partner; This is the best number | | Call tomorrow at 4:30 PM | tomorrow at four thirty | +1 16:30

## refuses Jessica 2
C Uh, I don't think so. I don't remember filling anything out. [30 opening] Doesn't remember the form
A No worries, it was probably a while ago. Can I ask, do you own your home?
C No, we rent. So I don't really see the point. [14 objection] Renting, can't put in solar
A Ah, okay, that does make it tricky. Do you think your landlord might be interested? I could send them something.
C I'm not going to give you my landlord's number, sorry. I'm just not interested. [10 ending] Not interested
A Totally fair. Thanks for telling me straight, {first}. Have a good one!
C You too.
= not_interested | 10 | {first} rents, so panels aren't an option. Not interested, and doesn't want to pass on the landlord's number. | Rents the home | Doesn't own the home | None | |

## talker Jessica 2
C Oh, hi! Yes, I did, I did. You know what it was? My neighbor, two doors down, he put them up last spring, and he showed me his bill, and it was eleven dollars. Eleven! And I'm sitting there with a hundred and eighty, and I thought, okay, what am I doing wrong here? [58 discovery] Neighbor pays $11, they pay $180
A Ha, eleven dollars, that's a good month. Do you own your place too?
C Yeah, since ninety-eight. So here's the thing, though. I was reading about the tax credit, and then the batteries, and my brother-in-law says don't get the batteries, but he also said don't get a microwave, so, you know. I don't really know who to believe anymore. [66 interested] Owner since 1998, unsure about batteries
A That makes sense. A specialist can tell you if a battery is even worth it for your house. What's the roof like?
C It's new, actually. We had that big storm in twenty twenty-one, took half the shingles off, and the insurance paid for most of it, which was a whole story by itself. But there's this huge oak tree on the south side, and I love that tree, I'm not cutting it down. [72 interested] New roof in 2021, big oak on the south side
A No, don't cut down the tree. There's usually another side of the roof that works.
C See, that's what I wanted to hear! Nobody told me that. Can they do the other side? [80 ready_for_specialist] Asking if the other side of the roof works
A They'd have to look at it, but yeah, that's exactly what they do. Honestly, I could just put you on with one of them right now, if you've got a few minutes.
C Sure, put them on. I've got all day. [90 ready_for_specialist] Agreed to talk to a specialist now
A Perfect, give me one second.
> transfer
-- bridged
H Hi {first}, {rep} here. I hear there's an oak tree we have to work around.
C There is, and it stays! It's older than the house. [91 ready_for_specialist] With a specialist, wants to keep the oak
H Then it stays. If the west side is free, that's usually more than enough for a house like yours.
C West side's wide open, it's just the garage. And what about the batteries, do I need one?
H Honestly, probably not. I'd run the numbers without it first, and we can always add one later.
C Ha! Wait till I tell my brother-in-law. [94 closing] Happy with the answer on batteries
= interested | 94 | {first} pays about $180 a month and wants panels on the west side, so the oak tree can stay. {rep} will price it without a battery first. | Owner since 1998; Bill about $180 a month; New roof in 2021; Oak tree on the south side must stay | Unsure whether a battery is worth it | Send a quote for the west side, without a battery | |
-- missed
C Well, that's a shame, I was just getting warmed up. Tomorrow morning, then. Ten? But not before my coffee. [84 closing] Wants a call tomorrow at ten
A Ten o'clock, after coffee. I've written that down. Thanks, {first}, this was fun.
C Same here. Bye-bye!
= callback | 84 | {first} pays about $180 a month, likes the idea and wants to know if the west side of the roof works. Nobody was free, so call tomorrow at ten. | Owner since 1998; Bill about $180 a month; New roof in 2021; Oak tree on the south side must stay | Unsure whether a battery is worth it | A specialist should call tomorrow at 10 AM | tomorrow at ten | +1 10:00

## ai Jessica 2
C Hang on. Are you a real person? You sound a little bit like a robot. [34 opening] Asked if this is an AI
A Ha, yeah, honestly? I'm an AI assistant. I can get you a person any time, though.
C Huh. Okay, well, at least you're honest about it. So what's this about? [44 discovery] Fine with talking to an AI
A It's about the solar quote you asked for. Two quick questions, and then a real specialist takes over. Do you own your home?
C Yeah, a small two-bedroom. [50 discovery] Owns a small two-bedroom house
A And what's your power bill like, roughly?
C Eighty bucks, maybe. Is it even worth it for a place that small? [52 objection] Pays $80, doubts that it's worth it
A Honestly, I don't know. It depends on the roof and how much sun you get. A specialist can run the numbers with you, and if it doesn't pay off, they'll tell you.
C Okay, I like that answer. Have them call me, then. Friday, after lunch. [70 closing] Wants a specialist to call on Friday after lunch
A Friday after lunch, I'll set that up. Thanks, {first}, and thanks for being nice to a robot.
C Ha! Bye, robot.
= callback | 70 | {first} owns a small house with an $80 bill and wants to know if solar pays off at all. Asked for a specialist to call on Friday after lunch. | Owns a two-bedroom house; Bill about $80 a month; Noticed that the caller is an AI | House may be too small for solar to pay off | A specialist should call on Friday at 1 PM | Friday after lunch | Fri 13:00

## compare Jessica 1
C Hi, yeah. So I'm actually getting a few quotes, I already have two. [55 discovery] Already has two other quotes
A Smart. What did you think of them so far?
C One guy was super pushy, and the other one just never called me back. [60 interested] Unhappy with both other companies
A Ugh, okay. Well, I called, so that's a start. What matters most to you, the price or, like, the warranty?
C The warranty, definitely. If something breaks up there, who comes out and fixes it? [68 interested] Cares most about warranty and repairs
A Good question, and I'd rather have a specialist give you the exact terms than guess. They could also come by and look at the roof. Would that work for you?
C Someone would come to the house? Yeah, okay. I'd want us both to be there, though. [76 interested] Open to a visit when both are home
A Of course. What day is good for both of you?
C Let me check with my better half. Can you call me Thursday, like nine thirty? [74 closing] Wants a call on Thursday at 9:30
A Thursday at nine thirty, got it. I'll have someone ready who knows the warranty inside out.
C That'd be great. Thanks!
A Thank you, {first}. Talk Thursday.
= callback | 74 | {first} is comparing three companies and cares most about the warranty and who does repairs. Open to a visit. Asked for a call on Thursday at 9:30. | Has two other quotes; Wants both of them there for a visit | Who repairs the panels if something breaks; Had pushy salespeople before | Call on Thursday at 9:30 AM with the warranty terms | Thursday at nine thirty | Thu 09:30

## impatient Jessica 1
C Yeah, hi, I've got like two minutes. What do you need from me? [50 opening] Has two minutes
A Two minutes is plenty. Do you own your home?
C Yep. And the bill's around two hundred. [64 interested] Owns the home, pays about $200 a month
A Wow, okay, then it's definitely worth a look. Can I put you through to a specialist who can price it for you?
C If it's quick, sure. [80 ready_for_specialist] Agreed to a specialist, short on time
A Great, one second.
> transfer
-- holding
C Hey, sorry, I can't wait any longer, I have to pick up my kid. Can they call me tomorrow at noon instead? [76 closing] Couldn't wait, wants a call tomorrow at noon
> stay
A Sure, no problem. I'll have them call you tomorrow at noon.
C Great. Thanks, bye.
= callback | 76 | {first} pays about $200 a month and wanted a price, but couldn't wait on hold. Asked for a call tomorrow at noon. | Owns the home; Bill about $200 a month; Has a child to pick up in the afternoon | No time to wait on the phone | A specialist should call tomorrow at noon | tomorrow at noon | +1 12:00
-- bridged
H Hi {first}, {rep} here, I'll be quick. Two hundred a month, and you own the place, right?
C Right. I just want a number, honestly. [86 ready_for_specialist] Only wants a price
H Fair enough. Give me your zip code, and I'll text you a range in five minutes.
C Eight oh two oh six. If the range looks good, you can call me tomorrow. [88 closing] Wants a price range by text today
= interested | 88 | {first} pays about $200 a month and has little time. {rep} promised a price range by text today and a call tomorrow. | Owns the home; Bill about $200 a month; Zip code 80206 | No time for long calls | Text the price range today | |
-- missed
C Okay, then no. Just call me tomorrow at noon. [74 closing] Wants a call tomorrow at noon
A Tomorrow at noon, got it. Thanks, {first}, bye!
= callback | 74 | {first} pays about $200 a month and agreed to a specialist, but nobody was free. Asked for a call tomorrow at noon. | Owns the home; Bill about $200 a month | No time to wait on the phone | A specialist should call tomorrow at noon | tomorrow at noon | +1 12:00

## vans Marcus 3
C Good, good. Is this about the form I filled in? [45 opening] Remembers the form
A It is, yeah. You wanted a quote on car insurance. When does your current policy run out?
C Uh, next month. And it's not just a car, it's two vans. I do tile work, so they're full of tools half the time. [64 discovery] Two work vans, renews next month
A Okay, so work vans, got it. And you'd want the tools covered too, or just the | vans themselves?
C! Yeah, yeah, exactly. Could you do all of it on one policy? [76 interested] Wants vans and tools on one policy
A I'm pretty sure that's something we can look at. The licensed agent can tell you for certain. Do you have a minute to talk to one now?
C Yeah, if it's quick. I'm on a job till four. [88 ready_for_specialist] Agreed to talk to an agent now
A I'll get one on the line for you. Hang on one second.
> transfer
-- bridged
H Hey {first}, {rep} here. So, two vans and the tools. What year are the vans?
C One's a twenty nineteen Transit, and the other one's older, a twenty fourteen.
H And is it just you driving, or somebody else too?
C Me and my brother. He drives the old one. [90 ready_for_specialist] With an agent, two drivers
H Okay, I can put both on one policy. I'll price it with the tools and send it over tonight.
C By email is best. And if you need me, call before nine, after that I'm on the job. [95 closing] Wants the price by email tonight
= interested | 95 | {first} needs two vans and tools on one policy from next month. {rep} is sending the price by email tonight. | 2019 and 2014 Ford Transit; Two drivers; Tile business, tools in the vans; Policy ends next month | | Email the price for both vans and the tools tonight | |
-- missed
C Ah, okay. Tomorrow at eight then, before I start. [84 closing] Wants a call tomorrow at eight
A Eight o'clock tomorrow, I'll make sure of it. Have a good day at work, {first}.
C Thanks. Bye.
= callback | 84 | {first} needs two work vans and tools on one policy from next month. Nobody was free, so call tomorrow at eight, before work. | Two vans for a tile business; Policy ends next month | | A licensed agent should call tomorrow at 8 AM | tomorrow at eight | +1 08:00

## happy Marcus 2
C Fine. Look, I already have insurance, so. [32 objection] Already insured
A Sure, most people I talk to do. Do you happen to know when yours renews?
C In the spring, March or something. But honestly, I'm happy with what I've got. [36 objection] Happy with the current insurer, renews in March
A That's good, actually. Would you switch for anything, or is it just not worth the hassle?
C I mean, if it was a lot cheaper. Like, a lot. [52 discovery] Would switch if it was a lot cheaper
A Okay, that's fair. A quote is free, and then at least you know if you're paying too much.
C How long does that take? I really don't want to sit on the phone for an hour. [58 interested] Doesn't want to spend long on a quote
A No, no, nothing like that. You'd talk to a licensed agent for a couple of minutes. I can have them call you closer to your renewal, if you like.
C Yeah, do that. Call me in two weeks or so, in the morning. [64 closing] Wants a call in two weeks
A Two weeks from now, around ten, I'll set that up. Thanks for your time, {first}.
C Okay, bye.
= callback | 64 | {first} is happy with the current insurer but would switch for a much lower price. Renews in March. Asked for a call in two weeks, in the morning. | Policy renews in March; Only switches for a much lower price | Happy with the current insurer; Doesn't want long phone calls | A licensed agent should call in two weeks | in two weeks, in the morning | +14 10:00

## upset Marcus 2
C Are you kidding me? This is the third call this week! [18 objection upset] Angry, third call this week
A I'm really sorry, that shouldn't happen. Can I just check what went wrong, so I can | sort it out for you?
C! No, listen. I was on the phone for an hour on Tuesday, and nobody could tell me anything! [12 objection upset] Spent an hour on the phone on Tuesday
A That sounds really frustrating, and I'm sorry. What was it that nobody could answer?
C Why my quote went up two hundred dollars from one day to the next. That's all I want to know. [30 objection upset] Quote went up $200, wants to know why
A Okay. That's a fair thing to ask, and I don't want to guess. Would it help if I got a licensed agent on right now? They can open your file and explain it.
C Fine. But I'm not explaining everything all over again. [48 ready_for_specialist] Agreed to a licensed agent
A You won't have to, I'll pass all of this on. One second.
> transfer
-- bridged
H Hi {first}, this is {rep}. I've read what happened, and I'm sorry about that hour on Tuesday. Let me open your quote.
C Okay. Thank you. Finally. [52 ready_for_specialist] With a licensed agent, calming down
H So, the two hundred dollars, that's a second driver. It was added on Tuesday evening. Did you mean to add somebody?
C What? No! I never added anybody.
H Then that's our mistake. I'm taking it off right now, and you're back to the old price.
C Okay. See, that's all I wanted. Thank you. [66 closing] Price corrected, happy again
= interested | 66 | {first} was upset because the quote had gone up by $200. {rep} found a second driver added by mistake and took it off. | Quote had a second driver by mistake; Spent an hour on the phone on Tuesday | Called three times in one week | Send the corrected quote today | |
-- missed
C You've got to be joking. Fine. Tomorrow at nine, and then somebody better call me. [36 closing upset] Upset, wants a call tomorrow at nine
A Tomorrow at nine. I've written down everything you told me, so you won't have to repeat it. And again, I'm sorry, {first}.
C Yeah. Bye.
= callback | 40 | {first} is upset: the quote went up by $200 and nobody could say why. Nobody was free now either. Call tomorrow at nine, with an answer. | Quote went up by $200; Spent an hour on the phone on Tuesday | Called three times in one week; Nobody could explain the price | Find out why the quote went up, then call tomorrow at 9 AM | tomorrow at nine | +1 09:00

## dnc Jessica,Marcus 1
C Who is this? How did you get this number? [25 opening] Asking where the number came from
A You filled in a form on our website, and this was the number on it.
C That was my son, he fills in everything he sees. I don't want any of this. [15 objection] The son filled in the form
A Oh, okay, I see. Should I | send you something in writing instead?
C! Listen, please just take me off your list and don't call here again. [0 ending] Asked not to be called again
= do_not_call | 0 | {first} never asked for a quote, a son filled in the form. Asked to be taken off the list and not to be called again. | A son filled in the form | Doesn't want calls | None, the number is blocked | |

## badline Marcus 1
C Hi, uh, you're breaking up a bit. [35 opening] The line is bad
A Oh, sorry about that. Is this better?
C A little. I can barely hear you, though. Say that again? [36 opening] Can barely hear us
A Sure. This is {agent}, with Northline Insurance. It's about the quote you asked for.
C Oh, the quote, right. I think it's the, in the garage it's always [38 opening] The line keeps breaking up
~ 7
S Hello, are you still there?
~ 6
S Sorry, I can't hear you. Can you hear me?
! trouble
~ 3
C Hey, sorry! I went outside, is that better? [45 discovery] Went outside, the line is better now
A Much better, hi! So, when does your current policy renew?
C Next month, I think. My wife handles all of that, though. [48 discovery] Renews next month, the wife handles insurance
A Got it. Should we call back when she's around?
C Yeah, after six is good. Tomorrow, maybe. [58 closing] Wants a call tomorrow after six
A Tomorrow after six, then. Thanks for going outside for me, {first}.
C Ha, no problem. Bye.
= callback | 58 | The line was bad until {first} went outside. The policy renews next month and the wife takes care of it. Call tomorrow after six. | Policy renews next month; The wife handles insurance; Bad reception in the garage | | Call tomorrow after 6 PM and ask for the wife | tomorrow after six | +1 18:00

## driving Marcus 1
C Hey, I'm driving right now, and it's pouring. Can this wait? [40 opening] Driving in the rain
A Oh, absolutely, please keep your eyes on the road. When should I try you again?
C Uh, tomorrow evening? I'm home by seven. [60 closing] Wants a call tomorrow at seven
A Tomorrow at seven, got it. It's just about the car insurance quote you asked for.
C Oh, right, yeah, I do want that. It runs out pretty soon. [66 closing] Wants the quote, the policy runs out soon
A Then we'll get it done tomorrow. Drive safe, {first}!
C Thanks. Bye!
= callback | 66 | {first} was driving but does want the quote, because the current policy runs out soon. Asked for a call tomorrow at seven. | Policy runs out soon; Home by seven in the evening | | Call tomorrow at 7 PM | tomorrow at seven | +1 19:00

## existing Marcus 2
C Northline? I'm already with you guys. I've been a customer for, what, six years? [45 opening] Customer for six years
A Oh, that's great to hear. Then thanks for sticking with us! You filled in a form last week, was that about changing something?
C Yeah, my daughter just got her license, so I need to add her. [70 interested] Wants to add a daughter to the policy
A Congratulations! Or, uh, good luck, I guess. Does she have her own car, or will she drive yours?
C Mine, for now. I'm a little scared of what that's going to cost, to be honest. [78 interested] Worried about what it will cost
A I get that. I can't tell you the price myself, but a licensed agent can, and they'll check if there's a discount for her too. Want me to connect you?
C Sure, let's do it. [88 ready_for_specialist] Agreed to talk to an agent now
A Great, hang on one second.
> transfer
-- bridged
H Hi {first}, {rep} here. Congratulations on the new driver! How old is she?
C Seventeen. She passed on the first try, so I guess that's something.
H It is, yeah. And is she still in school? There's a discount for good grades.
C She is. Mostly As, believe it or not. [90 ready_for_specialist] With an agent, good student discount
H Then that helps a lot. I'll add her from Monday, and you'll see the new price in your email today.
C That's easier than I thought. Thank you! [94 closing] Daughter added from Monday
= interested | 94 | {first} has been a customer for six years and needed to add a daughter, 17. {rep} added her from Monday with the good student discount. | Customer for six years; Daughter is 17, just got her license; Good grades | Worried about the new price | Email the new price today | |
-- missed
C That's okay. I'm home all day tomorrow. Maybe eleven? [82 closing] Wants a call tomorrow at eleven
A Tomorrow at eleven, perfect. Thanks, {first}, talk to you then.
C Bye now.
= callback | 82 | {first} has been a customer for six years and wants to add a daughter who just got her license. Nobody was free, so call tomorrow at eleven. | Customer for six years; Daughter just got her license | Worried about the new price | A licensed agent should call tomorrow at 11 AM | tomorrow at eleven | +1 11:00

## wrong Jessica,Marcus 1
C There's no {first} here. I think you've got the wrong number. [5 ending] Wrong number
A Oh, I'm so sorry. Have you had this number for long, if you don't mind me asking?
C About two years. I get calls for that person all the time, it's getting old. [5 ending] Has had the number for two years
A I bet. I'll take it off our list, so at least we won't bother you again. Have a nice day!
C Thanks, you too.
= wrong_number | 5 | This number belonged to {first}, but somebody else has had it for two years. | The number changed hands two years ago | | Look for a new number | |

## hangsup Jessica,Marcus 1
C Not interested, thanks. [4 ending] Said no and hung up
= not_interested | 4 | {first} said no and hung up right after the greeting. | | | None | |
> leaves

## notnow Jessica,Marcus 1
C I can't talk right now, I'm in the middle of something. [20 opening] Busy, can't talk now
A Oh, sorry about that. When's a better time to reach you?
C I don't know. Sometime next week, maybe. [28 opening] Maybe some time next week
A No problem at all, I'll try you again next week. Bye, {first}!
= callback | 28 | {first} was busy and couldn't talk. Maybe next week, but no day was agreed. | | | Try again next week | next week |

## haspanels Jessica 1
C Oh, we already have solar. We got it from somebody else in the spring. [8 objection] Already has solar panels
A Oh, nice! How's it working out for you so far?
C Great, actually. The bill's down to almost nothing, so we're all set. [6 ending] Happy with the panels they have
A That's great to hear. Then I won't take up any more of your time. Enjoy the sunshine, {first}!
C Thanks, you too. Bye.
= not_interested | 6 | {first} had panels put in by another company this spring and is happy with them. | Got solar panels in the spring | Already has panels | None | |

## soldcar Marcus 1
C Ah, no, I sold that car. [12 objection] Sold the car
A Oh, okay. Did you get another one, or are you going without for now?
C Without. I take the train these days, it's honestly so much less hassle. [8 ending] Takes the train, needs no car insurance
A I can believe that. Well, if you ever get another car, you know where to find us.
C Will do. Thanks for calling.
= not_interested | 8 | {first} sold the car and takes the train now, so there is nothing to insure. | Sold the car; Takes the train | Needs no car insurance | None | |

## switched Marcus 1
C I already switched, sorry. Somebody else called me first. [10 objection] Already switched to another insurer
A Ah, too bad for us. Did you get a good deal, at least?
C Pretty good, yeah. I'm locked in for a year now. [14 ending] Tied to the new insurer for a year
A Fair enough. Would it be okay if we checked in with you next fall?
C Uh, sure, why not. [22 ending] Fine with a call next fall
A Great. Thanks, {first}, have a good one.
= not_interested | 22 | {first} has just switched to another insurer and is tied to it for a year. A call next fall is fine. | Switched insurers recently; Tied for a year | Already has a new policy | Call again next fall | next fall |

## voicemail Jessica,Marcus 2
V Hi, you've reached {first}. I can't come to the phone right now, so please leave your name and number after the tone, and I'll get back to you as soon as I can.
> voicemail

## missed any 0
C Oh. Okay. Um, tomorrow afternoon, maybe? Around three. [70 closing] Wants a call tomorrow at three
A Tomorrow at three, got it. Someone will call you on this number. Thanks for your patience, {first}.
C Sure. Bye.
= callback | 70 | {first} wanted to talk to a specialist, but nobody was free. Asked for a call tomorrow at three. | | | A specialist should call tomorrow at 3 PM | tomorrow at three | +1 15:00

## person any 0
H Hi {first}, I'm a supervisor here. I just wanted to jump in for a second, is that all right?
C Oh, uh, sure. Hi. [60 discovery] A supervisor has taken over
H Is there anything I can clear up for you?
C No, it's fine. I was just going through the details with your colleague.
H Great. Then let me just make sure we've got the right number and a good time for you.
C This one's good. And evenings work best, usually. [68 closing] Best reached in the evening
= interested | 68 | A supervisor joined and cleared up the last questions. {first} is best reached in the evening. | Best reached in the evening | | Call again in the evening | |

## back any 0
C Oh, hi again. No, I think that was everything. [66 closing] No more questions
A Okay, great. Thanks for your time, {first}. Have a good one!
C You too, bye.
"""
CHAT = """
H Mm-hm, I see. Let me write that down.
C Okay, take your time.
H And is that something you'd want to start with this month?
C Yeah, the sooner the better, to be honest.
H Let me just check that for you. One moment.
C Sure, no rush.
H Okay, that looks good. Anything else you'd like to know?
C No, I think that covers it. Well, actually, is there anything I need to prepare?
H Just have your last bill ready, that's all.
C Oh, that's easy. It's right here on the fridge.
"""
VOICEMAIL = {"Jessica": "Hi {lead_first_name}, it's {agent_name} from Brightside Solar, about the quote you asked for. I'll try you again tomorrow. Have a great day!",
             "Marcus": "Hey {lead_first_name}, this is {agent_name} with Northline Insurance. It's about your car insurance quote, I'll try you another time. Take care!"}
HELLO = ("Hello?", "Hello?", "Hi?", "Yeah, hello?", "Hello, this is {first}.")

Turn = namedtuple("Turn", "kind text score stage upset note summary", defaults=(None, "", False, "", None))
SUMMARY = ("outcome", "interest", "summary", "facts", "objections", "next_step", "callback_time", "when")


def read_turns(text):
    """{section: [Turn, ...]}. The last thing a customer says in a section carries the summary of the call."""
    sections = {"main": []}
    turns = sections["main"]
    for line in text.strip().splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "--":
            turns = sections[rest] = []
        elif kind == "=":
            s = dict(zip(SUMMARY, (c.strip() for c in rest.split("|"))))
            s.update(interest=int(s["interest"]), **{k: [x.strip() for x in s[k].split(";") if x.strip()] for k in ("facts", "objections")})
            i = max(i for i, t in enumerate(turns) if t.kind[0] == "C")
            turns[i] = turns[i]._replace(summary=s)
        else:
            m = re.match(r"(.+?)(?: \[(\d+) (\w+)( upset)?\] (.+))?$", rest)
            turns.append(Turn(kind, m[1], m[2] and int(m[2]), m[3] or "", bool(m[4]), m[5] or ""))
    for name, turns in sections.items():
        if turns[-1].kind != ">":
            turns.append(Turn(">", "chat" if turns[0].kind == "H" else "end"))
    return sections


Script = namedtuple("Script", "name agents weight sections")
SCRIPTS = {}
for block in re.split(r"(?m)^## ", TALK)[1:]:
    head, body = block.split("\n", 1)
    name, agents, weight = head.split()
    SCRIPTS[name] = Script(name, agents.split(","), int(weight), read_turns(body))
CHAT = read_turns(CHAT)["main"][:-1]
decks = defaultdict(list)


def deal(agent, scripts=None):
    """The next script for this agent. Dealt like cards, so the lines don't all play the same conversation."""
    agent = agent if agent in VOICEMAIL else "Jessica"
    if not decks[agent]:
        mine = [s for s in SCRIPTS.values() if agent in s.agents]
        for cards in ([s for s in mine for _ in range(s.weight - 1)], mine):
            random.shuffle(cards)
            decks[agent] += cards
    return decks[agent].pop()


# ---------------------------------------------------------------------------- how it sounds
SYLLABLES = [np.sin(np.linspace(0.35, 2.8, n)) * loud for n in (14, 17, 20, 23) for loud in (0.55, 0.7, 0.85, 1)]
HIGH = ("Maria Aisha Lily Nina Grace Hannah Priya Elena Julia Sofia Chloe Rachel Olivia Emma Ava Megan Kayla Brenda Diane Carol Tiffany Angela "
        "Denise Monica Heather Lauren Natalie Vanessa Paige Joan Мария").split()
LOW = ("Tom Ben Sam Oscar Leo Victor Daniel Kevin Aaron Ivan Hugo Mike Brian Greg Derek Carlos Luis Tyrone Walter Frank Ray Dennis Todd Craig "
       "Jamal Eric Shawn Neil Howard Pete გიორგი").split()


def sound_of(text):
    """How saying this sounds: its loudness 100 times a second, and when each word is over."""
    parts, words, n = [], [], 0
    for w in text.split():
        for _ in range(max(1, len(re.findall(r"[aeiouy]+", w.lower())))):
            parts.append(random.choice(SYLLABLES))
            n += len(parts[-1])
        words.append((n / 100, w))
        if pause := 40 if w[-1] in ".?!" else 20 if w[-1] in ",:" else 0:
            parts.append(np.zeros(pause))
            n += pause
    return np.concatenate(parts if parts[-1].any() else parts[:-1]), words


@lru_cache
def mumble(pitch, seconds=5, rate=48000):
    """Somebody who talks without words, at 48 kHz (every third sample is 16 kHz, every second one 24). Loops, and gets its loudness later."""
    rng, t = np.random.default_rng(pitch), np.arange(seconds * rate) / rate

    def wander(low, high, per_second):
        points = rng.uniform(low, high, seconds * per_second)
        return np.interp(t, np.arange(len(points) + 1) / per_second, [*points, points[0]])
    f0 = pitch * wander(0.86, 1.18, 2)
    phase = np.cumsum(f0) / rate
    phase *= round(phase[-1]) / phase[-1] * 2 * np.pi
    f1, f2 = wander(280, 780, 5), wander(900, 2200, 5)
    x = sum(np.sin(k * phase) * (np.exp(-((k * f0 - f1) / 130) ** 2) + 0.4 * np.exp(-((k * f0 - f2) / 200) ** 2) + 0.02)
            for k in range(1, 3000 // pitch))
    return (x / np.sqrt((x * x).mean())).astype(np.float32)


def pitch_of(name, agent=False):
    return (190 if agent else 215) if name.split()[0] in (*HIGH, "Jessica", "Nino", "Dana") else (104 if agent else 122)


def timeline(log, seconds):
    """Both sides of a call: loudness 100 times a second."""
    out = np.zeros((2, int(seconds * 100) + 1))
    for side, at, loud in log:
        i = int(at * 100)
        part = out[side, i:i + len(loud)]
        np.maximum(part, loud[:len(part)], out=part)
    return out


def trace_of(log, seconds):
    x = timeline(log, seconds)
    x = x[:, :x.shape[1] // 25 * 25].reshape(2, -1, 25).max(axis=2)
    db = np.clip((20 * np.log10(x + 1e-4) + 55) / 43 * 100, 0, 100).round().astype(int)
    return {"step": 0.25, "c": db[0].tolist(), "a": db[1].tolist()}


def record(log, seconds, path, pitches):
    """The MP3 of a call: customer left, us right."""
    import soundfile as sf
    loud, at = timeline(log, seconds), np.arange(int(seconds * 16000)) / 160
    x = [np.interp(at, np.arange(loud.shape[1]), loud[s]) * np.resize(mumble(pitches[s])[::3], len(at)) for s in (0, 1)]
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, (np.stack(x, axis=1) * 0.5 + np.random.randn(len(at), 2) * 0.001).astype(np.float32), 16000, format="MP3")


def timings():
    """How long an answer took, in the stages the real one has."""
    total = int(np.clip(random.gauss(620, 120), 380, 1600))
    listen, think = int(total * random.uniform(0.38, 0.46)), int(total * random.uniform(0.2, 0.28))
    return {"turn_ms": listen, "stt_turn_ms": listen // 2, "llm_ttft_ms": think, "llm_ms": think + random.randint(60, 140),
            "tts_ms": random.randint(80, 140), "covered": random.random() < 0.15, "total_ms": total}


class Mic:
    """Notices when somebody at a real microphone has had their say."""

    def __init__(self):
        self.level = self.talked = self.last = 0.0

    def feed(self, x):
        rms = float(np.sqrt((x * x).mean())) if len(x) else 0.0
        self.level = max(self.level, rms)
        if rms > 0.01:
            self.talked, self.last = self.talked + len(x) / 16000, time.monotonic()

    async def turn(self):
        """Until they have said something and stopped. After 12 silent seconds the call goes on as if they had."""
        self.talked, began = 0.0, time.monotonic()
        while (time.monotonic() - self.last < 0.6 / SPEED) if self.talked > 0.3 / SPEED else (time.monotonic() - began < 12 / SPEED):
            await asyncio.sleep(0.05)


# ---------------------------------------------------------------------------- the players
sessions = deque(maxlen=80)


class DemoSession:
    """Plays a script where a CallSession would listen and think. Same methods, same events, in real time."""

    def __init__(self, ears, voice, llm, agent, settings, lead, transport, hooks, slot=-1, recording=None, phone=False, desk=True):
        from app.transports import BrowserTransport
        self.agent, self.settings, self.lead, self.tx, self.hooks = agent, settings, lead or {}, transport, hooks
        self.recording, self.phone = recording, phone
        self.mode, self.state, self.ended, self.end_reason = "ai", "", False, ""
        self.transcript, self.metrics, self.flags, self.taps = [], [], set(), set()
        self.rep_tx, self.rep_name, self.transfer_wanted = None, "", False
        self.started, self.t0, self.max_call_s = time.time(), time.monotonic(), settings["max_call_min"] * 60
        self.name = self.lead.get("name") or "there"
        self.mic = Mic() if isinstance(transport, BrowserTransport) else None        # a real person plays the customer
        self.rep_mic = None
        self.script = SCRIPTS["keen"] if self.mic else deal(agent["name"])
        self.pitches = pitch_of(self.name), pitch_of(agent["name"], True)
        self.noise = 0.009 if self.script.name == "badline" else random.uniform(0.0015, 0.003)
        self.scored = self.result = None               # what live scoring and the summary will say
        self.sounds = [[0, 0.0, np.zeros(1)], [1, 0.0, np.zeros(1)]]                # the latest thing each side said: side, when, loudness
        self.log, self.looked = [], 0.0
        self.saying = None                             # (line number, when each word is over) while the agent talks
        self.turn = asyncio.Lock()                     # one exchange at a time: what a supervisor adds comes after it
        self.rest, self.player, self.tasks = deque(), None, set()
        self.stayed = self.back = False                # they'd rather not wait; a person has just given the call back

    # what the call centre calls -----------------------------------------------
    async def start(self):
        from app.llm import greeting_text
        sessions.append(self)
        self._state("listening")
        greeting = greeting_text(self.agent, self.lead, self.settings, self.settings.get("disclose_ai", True) and self.phone)
        main = self.script.sections["main"]
        if main[0].kind != "V":
            main = [Turn("~", "1.6") if self.mic else Turn("C", random.choice(HELLO)), Turn("A", greeting), *main]
        self.rest = deque(main)
        self._go(self.rest)
        self._spawn(self._sound_out())

    async def stop(self, reason="hangup"):
        if self.ended:
            return
        self.ended, self.end_reason = True, reason
        for t in self.tasks - {asyncio.current_task()}:
            t.cancel()
        if self.recording:
            await asyncio.to_thread(record, self.log, self._now(), self.recording, self.pitches)
        await self.hooks.on_end(self)

    async def hang_up(self, reason):
        if not self.ended:
            with contextlib.suppress(Exception):
                await self.tx.hangup()
            await self.stop(reason)

    def feed(self, x):
        if self.mic and not self.ended:
            self.mic.feed(x)
            self._customer_sound(x)

    def feed_rep(self, x):
        if self.mode == "bridged" and not self.ended:
            self.rep_mic.feed(x)
            for tap in list(self.taps):
                tap(1, x)
            if self.mic:
                self._spawn(self.tx.send_audio((np.repeat(x, 3)[::2] * 32767).astype(np.int16)))

    def take_levels(self):
        now, out = self._now(), []
        for (_, at, loud), mic, noise in zip(self.sounds, (self.mic, self.rep_mic), (self.noise, 0.0005)):
            part = loud[max(0, int((self.looked - at) * 100)):max(0, int((now - at) * 100) + 1)]
            out.append(max(noise * random.uniform(0.6, 1.2), float(part.max(initial=0)), mic.level if mic else 0))
            if mic:
                mic.level = 0.0
        self.looked = now
        return tuple(out)

    def steer(self, text):
        pass

    async def say(self, text, **_):
        if self.back:
            return await self._carry_on(text)
        async with self.turn:
            if not self.ended and self.mode != "bridged":
                await self._agent(text, answer=False)

    async def hold(self):
        self.mode = "holding"
        async with self.turn:                          # let them finish; if a supervisor asked for this, the rest of the script waits
            self._go(deque([Turn("~", "8"), *self.script.sections.get("holding", (
                Turn("S", "Just getting them on the line for you."), Turn("~", "10"),
                Turn("S", "Thanks for hanging on, they should be with you any second.")))]))

    async def resume_ai(self, line=None, note=None):
        if self.ended or self.mode == "bridged":
            return
        if self.stayed:                                # they said themselves how they'd like to go on
            self.mode, self.transfer_wanted, self.stayed = "ai", False, False
        else:
            await self._carry_on(line)

    async def bridge(self, desk, name):
        self.mode, self.rep_name = "connecting", name
        await self.say(f"Okay, I've got {name} on the line for you now. Go ahead!")
        if self.ended or desk.closed:
            return False
        self._connect(desk, name, self.script.sections.get("bridged"))
        return True

    async def take_over(self, desk, name):
        if self.ended or self.mode not in ("ai", "holding"):
            return False
        self._hush()
        self._connect(desk, name)
        return True

    async def hand_back(self):
        if self.ended or self.mode != "bridged":
            return False
        self.player.cancel()
        self.mode, self.rep_mic, self.back = "ai", None, True
        self._state("listening")
        return True

    # how a call goes on -------------------------------------------------------
    def _connect(self, desk, name, turns=None):
        self.mode, self.rep_tx, self.rep_name, self.rep_mic = "bridged", desk, name, Mic()
        self._state("bridged")
        self._go(deque(turns or SCRIPTS["person"].sections["main"]))

    async def _carry_on(self, line):
        """The agent has the call again. If it asks when to call back, they answer; otherwise they go on where they were."""
        self.mode, self.transfer_wanted, self.back = "ai", False, False
        async with self.turn:
            while self.rest and self.rest[0].kind != "C":
                self.rest.popleft()
            if "back?" in (line or ""):
                rest = self.script.sections.get("missed") or SCRIPTS["missed"].sections["main"]
            else:
                rest = self.rest or SCRIPTS["back"].sections["main"]
            self._go(deque([Turn("S", line), *rest] if line else rest))

    def _go(self, turns):
        if self.player and self.player is not asyncio.current_task():
            self.player.cancel()
        self.player = self._spawn(self._play(turns))

    async def _play(self, turns):
        while turns:
            if turns[0].kind == "~":                   # in a silence, anybody may speak up
                await self._nap(float(turns.popleft().text))
                continue
            async with self.turn:
                while turns and turns[0].kind != "~":  # what a customer says and the answer to it belong together
                    t = turns.popleft()
                    await self._do(t, turns)
                    if t.kind in "ASH" and not (turns and turns[0].kind == "C!"):
                        break

    async def _do(self, t, turns):
        if t.kind in ("C", "C!", "V"):
            await self._customer(t)
        elif t.kind in "AS":
            await self._agent(self._fill(t.text), answer=t.kind == "A")
        elif t.kind == "H":
            await self.rep_mic.turn()
            self._line("human", self._fill(t.text))
        elif t.kind == "!":
            self.flags.add(t.text)
        elif t.text == "transfer":
            self.transfer_wanted = True
            self._spawn(self.hooks.on_transfer(self, "agent"))
        elif t.text == "stay":
            self.stayed = True
            self.hooks.on_stay(self)
            await self._nap(0.4)
        elif t.text == "chat" and len(self.transcript) < 60:
            turns += [*CHAT, t]
        elif t.text == "voicemail":
            from app.llm import greeting_text
            self.flags.add("voicemail")
            if message := self.agent.get("voicemail"):
                await self._nap(1.8)
                await self._agent(greeting_text({**self.agent, "first_message": message}, self.lead, self.settings, False), answer=False)
                self.flags.add("message_left")
            await self.hang_up("voicemail")
        else:
            await self._nap(1)
            await (self.hang_up("agent ended call") if t.text == "end" and random.random() < 0.7 else self.stop("caller hung up"))

    async def _customer(self, t):
        from app.pipeline import DNC_LINE, wants_no_calls
        text = self._fill(t.text)
        if t.kind != "C!":
            await self._nap(random.uniform(0.3, 0.9))
        if not self.saying:
            self._state("hearing")
        if self.mic:
            await self._wait_for_mic(text)
        else:
            await self._they_say(text)
        await self._nap(0.35)
        if t.score is not None:
            self.scored = t
        self.result = t.summary or self.result
        self._line("user", text)
        if wants_no_calls(text):
            self.flags.add("do_not_call")
            self.hooks.on_no_calls(self)
            await self._agent(DNC_LINE)
            await self.hang_up("asked not to be called")

    async def _they_say(self, text):
        """Word by word. During a long story the agent says "mm-hm"."""
        words, end = self._sound(0, text, random.uniform(0.1, 0.16))
        said, shown, nodded = [], 0.0, words[0][0]
        for at, w in words:
            await self._until(at)
            said.append(w)
            if at - shown > 0.3:
                shown = at
                self._event({"type": "partial", "text": " ".join(said)})
            if w[-1] in ",.!?" and at - nodded > 3.5 and end - at > 1.5 and self.mode == "ai":
                nodded = at
                self._event({"type": "murmur", "kind": random.choice(("mmhm", "mmhm", "yeah", "right"))})
                self._sound(1, "mm-hm", 0.05)
        await self._until(end)

    async def _wait_for_mic(self, text):
        """Somebody plays the customer. Whatever they say, the script goes on with its own line."""
        turn, words, n = self._spawn(self.mic.turn()), text.split(), 0
        while not turn.done():
            await self._nap(0.3)
            if self.mic.talked:
                n += 1
                self._event({"type": "partial", "text": " ".join(words[:n])})

    async def _agent(self, text, answer=True):
        """Think, then say it sentence by sentence. "|" is where the customer cuts in."""
        text, _, lost = (x.strip() for x in text.partition("|"))
        if answer:
            self._state("thinking")
            m = timings()
            await self._nap(m["total_ms"] / 1000 - 0.35)
            self.metrics.append(m)
            self._event({"type": "metrics", **m})
        self._state("speaking")
        whole = f"{text} {lost}".strip()
        words, end = self._sound(1, whole)
        self.saying, n = (len(self.transcript), words), 0
        for sentence in re.split(r"(?<=[.?!]) +", whole):
            self._line("agent", sentence, merge=n > 0)
            n += len(sentence.split())
            if lost and n > len(text.split()):         # they start to talk, and we need a moment to notice
                at = words[len(text.split()) - 1][0]
                await self._until(at - 0.45)
                self._spawn(self._stop_at(at))
                return
            await self._until(words[n - 1][0] + 0.3)
        await self._until(end)
        self.saying = None
        self._state("listening")

    async def _stop_at(self, at):
        await self._until(at)
        self._hush()
        self._state("hearing")

    def _hush(self):
        """The agent stops, and the transcript keeps only what was heard."""
        if self.saying:
            (n, words), self.saying = self.saying, None
            heard = [w for at, w in words if at <= self._now() + 0.05]
            sound = self.sounds[1]
            sound[2] = sound[2][:int((self._now() - sound[1]) * 100) + 1]
            self.transcript[n].update(text=" ".join(heard) + "—", cut=True)
            self._event({"type": "line_cut", "n": n, "text": self.transcript[n]["text"]})

    def facts(self):
        """What they have said about themselves so far: the facts of the summary, one after the other."""
        parts = self.script.sections
        facts = next((t.summary["facts"] for k in ("main", "missed", "bridged") for t in parts.get(k, ()) if t.summary), [])
        left, whole = (sum(t.kind[0] == "C" for t in turns) for turns in (self.rest, parts["main"]))
        return facts[:min(4, int(len(facts) * (1 - left / max(whole, left, 1))))]

    # small things -------------------------------------------------------------
    def _spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(lambda t: (self.tasks.discard(t), t.cancelled() or t.exception() and print(f"[demo] {t.exception()!r}", flush=True)))
        return t

    def _event(self, data):
        if not self.ended:
            self.hooks.on_event(self, data)

    def _state(self, state):
        state = "bridged" if self.mode == "bridged" else state
        if state != self.state:
            self.state = state
            self._event({"type": "state", "state": state})

    def _line(self, role, text, merge=False):
        if merge:
            self.transcript[-1]["text"] += " " + text
        else:
            self.transcript.append({"role": role, "text": text, "t": round(time.time() - self.started, 1)})
        self._event({"type": "line", "n": len(self.transcript) - 1, **self.transcript[-1]})

    def _fill(self, text):
        rep = "Sam" if self.rep_name == "my colleague" else self.rep_name              # the owner's desk has no first name
        return text.replace("{first}", self.name.split()[0]).replace("{rep}", rep).replace("{agent}", self.agent["name"])

    def _now(self):
        """Seconds since the call began, at the speed of the demo."""
        return (time.monotonic() - self.t0) * SPEED

    async def _nap(self, seconds):
        await asyncio.sleep(max(0, seconds) / SPEED)

    async def _until(self, t):
        await self._nap(t - self._now())

    def _sound(self, side, text, loud=0.15):
        """Begin to say this. Returns when each word is over, and when all of it is."""
        shape, words = sound_of(text)
        at = self._now()
        self.sounds[side] = [side, at, shape * loud]
        self.log.append(self.sounds[side])
        return [(at + t, w) for t, w in words], at + len(shape) / 100

    async def _sound_out(self):
        """What it sounds like, for whoever hears it: people listening in, a specialist, somebody who plays the customer."""
        k = 0
        while True:
            k += 1
            await asyncio.sleep(max(0, self.t0 + k * 0.04 - time.monotonic()))
            bridged = self.mode == "bridged"
            if not self.mic and (self.taps or bridged):
                self._customer_sound(self._wave(0)[::3])
            if not bridged and (self.taps or self.mic):
                x = self._wave(1)
                for tap in list(self.taps):
                    tap(1, x[::3])
                if self.mic:
                    await self.tx.send_audio((x[::2] * 32767).astype(np.int16))

    def _wave(self, side):
        """The next 40 ms of that side at 48 kHz."""
        _, at, loud = self.sounds[side]
        voice, now = mumble(self.pitches[side]), self._now()
        i = int((time.monotonic() - self.t0) * 48000) % (len(voice) - 1920)
        shape = np.interp((now - at + np.arange(1920) / 48000 * SPEED) * 100, np.arange(len(loud)), loud, left=0, right=0)
        return (voice[i:i + 1920] * shape * 0.5 + np.random.randn(1920) * (0.001 if side else self.noise)).astype(np.float32)

    def _customer_sound(self, x):
        for tap in list(self.taps):
            tap(0, x)
        if self.mode == "bridged":
            self.rep_tx.send_audio((np.clip(x, -1, 1) * 32767).astype(np.int16))


class DemoCustomer:
    """The phone line of a practice call. What the customer says is in the script that the session plays."""
    rate, closed = 24000, False

    def __init__(self, voice, llm, lead):
        self.persona = random.choices(("no_answer", "busy_line", "talks"), (14, 4, 82))[0]

    async def run(self, session):
        while not session.ended:
            await asyncio.sleep(0.2)

    async def send_audio(self, pcm):
        pass

    async def on_event(self, data):
        pass

    clear = hangup = lambda self: asyncio.sleep(0)


class DemoLLM:
    """Scoring and summaries come from the script of the call they are about."""

    async def warm(self, messages, slot):
        pass

    async def json(self, system, user, schema, slot=-1, max_tokens=400):
        from app.llm import LIVE_SCHEMA, NOTE_SCHEMA
        await asyncio.sleep(random.uniform(0.3, 0.9) / SPEED)
        s = max(sessions, key=lambda s: sum(1 if line["text"] in user else -1 for line in s.transcript))
        now = s.scored or Turn("C", "", 40, "opening", False, "Just picked up")
        if schema is LIVE_SCHEMA:
            return {"interest": now.score, "stage": now.stage, "upset": now.upset}
        if schema is NOTE_SCHEMA:
            return {"note": now.note, "facts": s.facts()}
        if r := s.result:
            return summary_of(r, s._fill, re.match(r"Call on \w+, (\w+ \d+ \d+)", user)[1])
        return {"summary": f"The call ended early. {now.note}.", "outcome": "interested" if now.score >= 70 else "other", "interest": now.score,
                "facts": [], "objections": [], "next_step": "Call again", "callback_time": "", "callback_iso": ""}


def summary_of(r, fill, day):
    """A summary the way the model writes it. `day` is the date of the call, like December 25 2026."""
    iso = ""
    if r["when"]:
        date, (n, at) = dt.datetime.strptime(day, "%B %d %Y"), r["when"].split()
        n = int(n) if n[0] == "+" else ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun").index(n) - date.weekday()
        iso = f"{date + dt.timedelta(n if n > 0 else n + 7):%Y-%m-%d}T{at}"
    return {**{k: v for k, v in r.items() if k != "when"}, "summary": fill(r["summary"]), "callback_iso": iso}


class DemoVoice:
    natural = True

    def load(self):
        time.sleep(1.5 / SPEED)

    async def run(self):
        await asyncio.Event().wait()

    async def say(self, text, person, turn=None, speed=1.0, **_):
        """For the voice preview."""
        shape, _ = sound_of(text)
        x = np.resize(mumble(pitch_of(person, True))[::2], len(shape) * 240)
        yield (x * np.interp(np.arange(len(x)) / 240, np.arange(len(shape)), shape) * 0.1).astype(np.float32)

    clear = say


def demo_ears():
    time.sleep(1.5 / SPEED)
    return object()


class DemoServices:
    """The language model and the voice service, up after a few seconds."""

    def __init__(self, on_change):
        self.on_change, self.up = on_change, False

    async def start(self):
        asyncio.get_running_loop().call_later(4 / SPEED, self.ready)

    def ready(self):
        self.up = True
        self.on_change()

    async def stop(self):
        pass

    def status(self):
        return [{"name": name, "label": label, "up": self.up, "restarts": 0}
                for name, label in (("brain", "Language model"), ("voice", "Natural voice"))]

    def llm_is_broken(self):
        pass


def install(server, speed=1):
    """Put the players in the place of everything that needs the graphics card."""
    global SPEED
    from app import calls
    SPEED = speed
    server.Ears, server.Voice = demo_ears, DemoVoice
    server.llm = server.cc.llm = DemoLLM()
    server.services = server.cc.services = DemoServices(server.cc.health_changed)
    calls.CallSession, calls.PracticeCustomer = DemoSession, DemoCustomer
    calls.ANALYSIS_GAP_S /= speed
    calls.read_gpu = lambda: {"name": "NVIDIA GeForce RTX 3080", "used_mb": random.randint(7900, 8300), "total_mb": 10240,
                              "temp_c": random.randint(58, 66)}
    for pitch in (215, 122, 190, 104):                 # all voices now, so that no call has to wait for one
        mumble(pitch)


# ---------------------------------------------------------------------------- thirty days of history
LAST = ("Lopez Becker Khan Ortiz Chen Patel Walsh Novak Reed Fischer Moreau Silva Grant Kim Rossi Hughes Berg Costa Lindqvist Price Nguyen "
        "Murphy Brooks Coleman Sanders Ramirez Foster Bryant Hayes Myers Sullivan Woods Dixon Hunt Palmer Wagner Ruiz Dunn Harper Lawson "
        "Beck Fuller").split()
AREAS = ("212 718 917 617 202 305 404 407 215 704 313 614 312 773 512 214 713 615 504 612 314 816 303 720 719 480 505 801 702 213 310 415 619 408 916 "
         "503 206 253 360 541").split()
TRADES = ("Tiles", "Plumbing", "Landscaping", "Bakery", "Roofing", "Auto Repair", "Dental", "Florist", "Catering", "Electric")
CARS = [f"{year} {car}" for year in range(2009, 2025) for car in ("Ford Transit", "Honda Civic", "Toyota Camry", "Subaru Outback", "Chevy Tahoe")]
# name, whose, from and until how many days ago, leads, calls a day, campaign, what the leads came with
LISTS = (("Home show, Denver", "Jessica", 29, 13, 290, 33, "Home show follow-up",
          {"Booth": ("Main hall", "Garden tent"), "Roof": ("Shingles", "Tile", "Metal")}),
         ("Renewals Q1", "Marcus", 20, 4, 340, 38, "Renewals Q1", {"Car": CARS, "Renews": ("January", "February", "March")}),
         ("December web leads", "Jessica", 11, 0, 430, 52, None,
          {"Monthly bill": [f"${n}" for n in range(80, 270, 10)], "Source": ("Website form", "Facebook ad", "Price calculator")}))
EVERYDAY = ("voicemail", "hangsup", "notnow", "haspanels", "soldcar", "switched", "refuses", "happy", "wrong")
NOTES = ("", "", "", "Filled in the website form", "Asked for a call in the evening", "Compared prices with a competitor",
         "Owns a three-bedroom house", "Downloaded the brochure", "Prefers texts", "Speaks fast, ask to repeat the number")


def new_leads(n, taken, first=()):
    """People with unlisted numbers: 555-01xx is reserved for fiction, so these can never reach anybody."""
    out, names = [], [*first]
    while len(out) < n:
        name = names.pop(0) if names else f"{random.choice(HIGH[:-1] + LOW[:-1])} {random.choice(LAST)}"
        phone = f"+1{random.choice(AREAS)}55501{random.randint(0, 99):02d}"
        if phone not in taken:
            taken.add(phone)
            company = f"{name.split()[1]} {random.choice(TRADES)}" if random.random() < 0.18 else ""
            mail = f"{name.lower().replace(' ', '.')}@example.com" if random.random() < 0.6 and name.isascii() else ""
            out.append({"name": name, "phone": phone, "company": company, "email": mail, "notes": random.choice(NOTES)})
    return out


def on_paper(turns, fill, rep):
    """A conversation as the call centre would have written it down: transcript, marks, sounds and length."""
    t, lines, marks, log, score = 0.5, [], [], [], None

    def speak(side, role, text, loud, **more):
        nonlocal t
        shape, _ = sound_of(text)
        log.append((side, t, shape * loud))
        after = 0.35 if side == 0 else 0
        lines.append({"role": role, "text": text, "t": round(t + (len(shape) / 100 + after if side == 0 else 0), 1), **more})
        t += len(shape) / 100 + after

    for i, turn in enumerate(turns):
        text = fill(turn.text)
        if turn.kind in ("C", "C!", "V"):
            t += random.uniform(0.3, 0.9) if turn.kind == "C" else 0
            speak(0, "user", text, 0.13)
            if turn.score is not None and abs(turn.score - (-9 if score is None else score)) >= 5:
                score = turn.score
                marks.append({"t": round(t + 2, 1), "kind": "interest", "value": score, "text": turn.note})
        elif turn.kind in "AS":
            t += 0.3
            heard, _, lost = (x.strip() for x in text.partition("|"))
            speak(1, "agent", heard + "—" if lost else heard, 0.15, **({"cut": True} if lost else {}))
        elif turn.kind == "H":
            t += random.uniform(0.4, 0.9)
            speak(1, "human", text, 0.14)
        elif turn.kind == "~":
            t += float(turn.text)
        elif turn.text == "transfer":
            marks += [{"t": round(t - 1, 1), "kind": "agreed", "text": "Agreed to talk to a specialist"},
                      {"t": round(t, 1), "kind": "ringing", "text": "Ringing the desk"}]
            t += random.uniform(3, 9)
            if rep:
                marks.append({"t": round(t, 1), "kind": "person", "text": f"{rep} picked up"})
                speak(1, "agent", f"Okay, I've got {rep} on the line for you now. Go ahead!", 0.15)
            elif turns[i + 1].kind == "S":
                marks.append({"t": round(t, 1), "kind": "missed", "text": "Nobody at the desk picked up"})
    return lines, sorted(marks, key=lambda m: m["t"]), log, t + 1


def write_history(db):
    """What the call centre did in the last thirty days, straight into the database. Returns the recordings that still have to be made."""
    from app.calls import FLAG_MARKS, NOBODY_FREE
    from app.config import RECORDINGS_DIR
    from app.db import hash_password, new_id
    from app.llm import greeting_text
    from app.pipeline import DNC_LINE
    random.seed(12)
    now, today = time.time(), dt.datetime.combine(dt.date.today(), dt.time())
    db.save_settings({"company_name": "Brightside"})
    agents = {a["name"]: db.update("agents", a["id"], {"voicemail": VOICEMAIL[a["name"]]}) for a in db.q("SELECT * FROM agents")}
    settings, pw = db.settings(), hash_password(PASSWORD)
    for name, role in (("Dana", "admin"), ("Nino", "retention"), ("Giorgi", "retention")):
        db.insert("users", {"name": name, "username": name.lower(), "role": role, "pw": pw})
    taken, calls, leads, blocked, made = set(), [], [], [], []

    def one_call(lead, agent, camp, at):
        """Ring them, and change the lead the way the call centre would."""
        call = {"id": new_id(), "agent_id": agent["id"], "agent_name": agent["name"], "lead_id": lead["id"], "lead_name": lead["name"],
                "phone": lead["phone"], "campaign_id": camp, "channel": "phone", "started": at, "duration": 0, "score": None, "hot": 0,
                "transcript": [], "marks": [], "metrics": []}
        lead.update(attempts=lead["attempts"] + 1, last_call_id=call["id"], last_call_at=at, callback_ts=None, callback_at="")
        calls.append(call)
        r = random.random()
        if r < 0.57:
            outcome = "no_answer" if r < 0.51 else "busy"
            call.update(outcome=outcome, end_reason=outcome, ended=at + (27 if r < 0.51 else 4))
            lead.update(status=outcome, due=at + random.uniform(20, 28) * 3600)
            return
        script = deal(agent["name"])
        while script.name not in EVERYDAY and random.random() < 0.8:       # the live floor gets more of the good ones than life does
            script = deal(agent["name"])
        parts, turns = script.sections, [*script.sections["main"]]
        rep = random.choice(("Nino", "Nino", "Giorgi")) if "bridged" in parts and random.random() < 0.82 else ""
        if "bridged" in parts and rep:
            turns += parts["bridged"]
        elif "bridged" in parts:
            turns += [Turn("S", NOBODY_FREE), *parts["missed"]]
        if script.name == "voicemail":
            turns.append(Turn("S", greeting_text({**agent, "first_message": agent["voicemail"]}, lead, settings, False)))
        else:
            turns = [Turn("C", random.choice(HELLO)), Turn("A", greeting_text(agent, lead, settings, True)), *turns]
        if script.name == "dnc":
            turns.append(Turn("A", DNC_LINE))

        def fill(text):
            return text.replace("{first}", lead["name"].split()[0]).replace("{rep}", rep).replace("{agent}", agent["name"])
        lines, marks, log, seconds = on_paper(turns, fill, rep)
        result = next((t.summary for t in reversed(turns) if t.summary), None)
        when = dt.datetime.fromtimestamp(at)
        if result:
            s = summary_of(result, fill, f"{when:%B %d %Y}")
            outcome = "transferred" if rep else s["outcome"]
        else:
            s = {"summary": "Voicemail picked up; the agent left its message.", "interest": None, "facts": [], "objections": [],
                 "next_step": "Call again", "callback_time": "", "callback_iso": ""}
            outcome = "voicemail"
        last = next((t for t in reversed(turns) if t.score is not None), None)
        for flag in {"voicemail": ("voicemail", "message_left"), "dnc": ("do_not_call",), "badline": ("trouble",)}.get(script.name, ()):
            marks.append({"t": lines[-1 if flag == "message_left" else -2]["t"], "kind": FLAG_MARKS[flag][0], "text": FLAG_MARKS[flag][1]})
        missed = "bridged" in parts and not rep
        hot = outcome in ("interested", "transferred") or missed or (s["interest"] or 0) >= settings["interest_threshold"]
        call.update(
            outcome=outcome, ended=at + seconds, duration=round(seconds), summary=s["summary"], score=s["interest"], hot=int(hot),
            stage=last.stage if last else "", facts=s["facts"], objections=s["objections"], next_step=s["next_step"], callback_at=s["callback_time"],
            end_reason="voicemail" if outcome == "voicemail" else "asked not to be called" if script.name == "dnc" else f"{rep} ended the call" if rep
            else random.choice(("agent ended call", "agent ended call", "caller hung up")[2 * (script.name == "hangsup"):]),
            transfer_status="bridged" if rep else "missed" if missed else "", transferred_to=rep, transcript=lines,
            marks=sorted(marks, key=lambda m: m["t"]), log=log, script=script.name, avg_response_ms=int(random.gauss(620, 65)) if last else None,
            metrics=[timings() for line in lines if line["role"] == "agent"] if last else [])
        lead.update(status=outcome, score=s["interest"], last_summary=s["summary"], callback_at=s["callback_time"], due=None)
        if outcome == "voicemail":
            lead["due"] = at + random.uniform(20, 28) * 3600
        if s["callback_iso"]:
            lead["callback_ts"] = lead["due"] = dt.datetime.fromisoformat(s["callback_iso"]).timestamp()
        if outcome == "do_not_call":
            blocked.append((lead["phone"], "Asked on a call", at + seconds))
        if rep and at < now - 7200 and (verdict := random.choices(("won", "follow_up", "lost", ""), (45, 15, 18, 22))[0]):
            note = {"won": "Signed today.", "lost": "Went with somebody else.", "follow_up": "Wants to think about it."}[verdict]
            call.update(disposition=verdict, disposition_note=note)
            lead.update(status="callback" if verdict == "follow_up" else verdict, callback_ts=None, due=None)

    for name, who, first, last, count, per_day, campaign, extra in LISTS:
        agent, camp = agents[who], None
        mine = [{**l, "id": new_id(), "list": name, "extra": {k: random.choice(v) for k, v in extra.items()}, "status": "new", "score": None,
                 "attempts": 0, "last_summary": "", "last_call_id": None, "last_call_at": None, "callback_at": "", "callback_ts": None, "due": None,
                 "created": (today - dt.timedelta(first + 1)).timestamp() + 36000 + i}
                for i, l in enumerate(new_leads(count, taken, ["გიორგი ბერიძე", "Мария Соколова"] if campaign is None else ()))]
        if campaign:
            camp = new_id()
        fresh = deque(mine)
        for day in range(first, last - 1, -1):
            date = today - dt.timedelta(day)
            if date.weekday() == 6:
                continue
            hours = random.choices(range(9, 19), (3, 6, 8, 8, 5, 6, 8, 9, 8, 5), k=random.randint(per_day - 6, per_day + 6))
            for at in sorted(date.timestamp() + (h + random.random()) * 3600 for h in hours):
                if at > now - 300:
                    break
                lead = next((l for l in mine if l["due"] and l["due"] <= at and l["attempts"] < 4), None) or (fresh.popleft() if fresh else None)
                if lead:
                    one_call(lead, agent, camp, at)
        for l in mine:                                 # old promises have been kept by now
            if l["callback_ts"] and l["callback_ts"] < today.timestamp():
                l.update(status=random.choice(("won", "lost", "not_interested", "contacted")), callback_ts=None, callback_at="")
        leads += mine
        if campaign:
            begin, end = (today - dt.timedelta(first)).timestamp() + 32400, max(c["ended"] for c in calls if c["campaign_id"] == camp)
            db.x("INSERT INTO campaigns(id,name,agent_ids,line,concurrency,max_attempts,retry_min,status,created,ended) "
                 "VALUES(?,?,?,'phone',8,3,1440,'finished',?,?)", (camp, campaign, json.dumps([agent["id"]]), begin, end))
            db.many("INSERT INTO campaign_leads(campaign_id,lead_id,state,attempts,pos,status0) VALUES(?,?,?,?,?,'new')",
                    [(camp, l["id"], "done" if l["attempts"] else "skipped", l["attempts"], i) for i, l in enumerate(mine)])

    calls.sort(key=lambda c: c["started"])
    talks = [c for c in calls if c.get("log")]
    seen = set()
    for c in reversed(talks[-60:]):
        c["trace"] = trace_of(c["log"], c["duration"])
        if c["script"] not in seen and len(made) < 12:
            seen.add(c["script"])
            c["recording"] = f"{c['id']}.mp3"
            pitches = pitch_of(c["lead_name"]), pitch_of(c["agent_name"], True)
            made.append((c["log"], c["duration"], RECORDINGS_DIR / c["recording"], pitches))
    columns = [r["name"] for r in db.q("PRAGMA table_info(calls)")]
    default = {"facts": [], "objections": [], "trace": {"step": 0.25, "c": [], "a": []}, "avg_response_ms": None}
    db.many(f"INSERT INTO calls({','.join(columns)}) VALUES({','.join('?' * len(columns))})",
            [tuple(db._enc({k: c.get(k, default.get(k, "")) for k in columns}).values()) for c in calls])
    from app import phones
    for l in leads:
        l.update(updated=l["last_call_at"] or l["created"], tz=phones.zone(l["phone"]))
        del l["due"]
    db.many(f"INSERT INTO leads({','.join(leads[0])}) VALUES({','.join('?' * len(leads[0]))})", [tuple(db._enc(l).values()) for l in leads])
    blocked += [(l["phone"], "Added by hand", now - random.uniform(1, 25) * 86400) for l in new_leads(9, taken)]
    db.many("INSERT OR IGNORE INTO dnc(phone,reason,added) VALUES(?,?,?)", blocked)
    random.seed()
    db.add_leads([{**l, "practice": 1} for l in new_leads(1200, taken, ["Hannah Moreau", "Мария Орлова", "Victor Silva"])], "Practice")
    print(f"History: {len(calls)} calls, {len(leads)} leads, {len(blocked)} blocked numbers", flush=True)
    return made


# ---------------------------------------------------------------------------- the specialists
async def specialist(name, site):
    """Somebody at another computer: logs in, picks up when it rings (mostly), talks for a while, hangs up."""
    import ssl

    import httpx
    import websockets
    tls = ssl.create_default_context()
    tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
    async with httpx.AsyncClient(verify=False) as http:
        r = await http.post(site + "/api/login", json={"username": name.lower(), "password": PASSWORD})
        cookie = {"Cookie": f"cc_session={r.cookies['cc_session']}"}

    def connect(path):
        return websockets.connect("wss" + site[5:] + path, ssl=tls, origin=site, additional_headers=cookie, max_queue=None)

    async def pick_up(client, call_id):
        await asyncio.sleep(random.uniform(2, 5) / SPEED)
        async with connect(f"/ws/desk/{call_id}?client={client}") as ws:
            loud_at, connected, over = time.monotonic(), False, False

            async def listen():
                nonlocal loud_at, connected, over
                async for m in ws:
                    if isinstance(m, str):
                        connected = connected or json.loads(m)["type"] == "connected"
                    elif np.abs(np.frombuffer(m, np.int16)).max(initial=0) > 1500:
                        loud_at = time.monotonic()
                over = True
            ears, voice = asyncio.create_task(listen()), mumble(pitch_of(name, True))[::3]
            began, k, shape, since, spoke = time.monotonic(), 0, np.zeros(1), 0.0, False
            session, at_least = next(s for s in sessions if s.call_id == call_id), random.uniform(20, 40)
            lines = [t.text for s in SCRIPTS.values() for t in s.sections.get("bridged", ()) if t.kind == "H"]
            while not over and time.monotonic() - began < (at_least if session.result else 70) / SPEED:      # the last word is said by then
                now = time.monotonic()
                done = since + len(shape) / 100 / SPEED
                my_turn = loud_at > done or not spoke or now > done + 5 / SPEED
                if connected and my_turn and now > done + 0.9 / SPEED and now - loud_at > 0.7 / SPEED:
                    shape, since, spoke = sound_of(random.choice(lines))[0], now, True
                x = np.interp((now - since + np.arange(640) / 16000) * 100 * SPEED, np.arange(len(shape)), shape, left=0, right=0)
                i = k * 640 % (len(voice) - 640)
                await ws.send((np.clip(voice[i:i + 640] * x * 0.12, -1, 1) * 32767).astype(np.int16).tobytes())
                k += 1
                await asyncio.sleep(max(0, began + k * 0.04 - time.monotonic()))
            if not over:
                await ws.send(json.dumps({"type": "hangup"}))
            ears.cancel()

    async with connect("/ws/events") as ws:
        client, talk = json.loads(await ws.recv())["client"], None
        await ws.send(json.dumps({"type": "desk", "available": True}))
        async for m in ws:
            m = json.loads(m)
            if m["type"] == "transfer_ringing" and m.get("to") in (None, "", name) and (not talk or talk.done()) and random.random() < 0.85:
                talk = asyncio.create_task(pick_up(client, m["call_id"]))


async def main(args):
    import httpx

    import run
    from app import config, server
    install(server, 5 if args.fast else 1)
    recordings = [] if server.db.one("SELECT 1 FROM users") else write_history(server.db)          # AIAGENT_DATA from last time
    floor = asyncio.create_task(run.main(host="127.0.0.1"))
    while not server.cc.ready and not floor.done():
        await asyncio.sleep(0.1)
    if not floor.done():
        print(f"Log in at https://localhost:{config.LAN_PORT} as dana (supervisor), nino or giorgi (specialists), password {PASSWORD}",
              flush=True)
        site = f"https://127.0.0.1:{config.LAN_PORT}"
        desks = [asyncio.create_task(specialist(name, site)) for name in ("Nino", "Giorgi") if args.specialists]
        async with httpx.AsyncClient() as http:
            agents = [a["id"] for a in server.db.q("SELECT id FROM agents")]
            r = await http.post(f"http://127.0.0.1:{config.HTTP_PORT}/api/campaigns", timeout=30, json={
                "name": "Practice floor", "agent_ids": agents, "list": "Practice", "concurrency": args.calls, "max_attempts": 2, "retry_min": 15})
            if r.status_code != 200:
                print("The practice campaign did not start:", r.text, flush=True)
        for job in recordings:
            await asyncio.to_thread(record, *job)
    problem = await floor
    for d in desks:
        d.cancel()
    return problem


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("port", nargs="?", type=int, default=8100)
    p.add_argument("--calls", type=int, default=10)
    p.add_argument("--specialists", action="store_true")
    p.add_argument("--fast", action="store_true")
    options = p.parse_args()
    folder = os.environ.get("AIAGENT_DATA")
    if not folder:
        for old in Path(tempfile.gettempdir()).glob("demo-floor-*"):
            with contextlib.suppress(OSError):         # one that is running has its lock file open, one that is starting has none yet
                (old / "app.lock").unlink()
                shutil.rmtree(old)
        folder = tempfile.mkdtemp(prefix="demo-floor-")
    os.environ.update(AIAGENT_DATA=folder, HTTP_PORT=str(options.port), LAN_PORT=str(options.port + 1))
    sys.exit(asyncio.run(main(options)))
