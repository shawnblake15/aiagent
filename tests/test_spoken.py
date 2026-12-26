import pytest

from app.spoken import spoken


@pytest.mark.parametrize("written, said", [
    ("It's about $150 a month.", "It's about a hundred and fifty dollars a month."),
    ("$60-$90/mo", "sixty to ninety dollars a month"),
    ("That's $99.95 per year", "That's ninety-nine ninety-five per year"),
    ("It's $185.50.", "It's a hundred and eighty-five dollars and fifty cents."),
    ("£100.01", "a hundred pounds and one penny"),
    ("$1.5 million in savings", "one point five million dollars in savings"),
    ("$1,200", "twelve hundred dollars"),
    ("£1 or €2", "one pound or two euros"),
    ("Tomorrow at 4:30 PM works.", "Tomorrow at four thirty p.m. works."),
    ("around 10am or 16:05", "around ten a.m. or four oh five p.m."),
    ("at 4:00", "at four o'clock"),
    ("on Dec 25th", "on December twenty-fifth"),
    ("March 3, 2027", "March third, twenty twenty-seven"),
    ("on 12/25/2026", "on December twenty-fifth, twenty twenty-six"),
    ("call +1 555 123 4567", "call one, five five five, one two three, four five six seven"),
    ("it's 555-0142", "it's five five five, zero one four two"),
    ("the 21st and 30th", "the twenty-first and thirtieth"),
    ("save 20% or 3.5%", "save twenty percent or three point five percent"),
    ("we're here 24/7", "we're here twenty-four seven"),
    ("2005 and 2026", "two thousand five and twenty twenty-six"),
    ("a 6 kWh system, 1,850 sq ft", "a six kilowatt hours system, one thousand eight hundred and fifty square feet"),
    ("email sam.lee@bright-sun.com", "email sam dot lee at bright dash sun dot com"),
    ("see www.brightside.com/quote", "see brightside dot com"),
    ("5-10 minutes", "five to ten minutes"),
    ("#1 choice, 3 of 4", "number one choice, three of four"),
    ("So \u2014 yeah, I\u2019m good\u2026", "So, yeah, I'm good..."),
    ("Dr. Lee & Mr. Ortiz", "Doctor Lee and Mister Ortiz"),
    ("Yeah, no worries.", "Yeah, no worries."),
    ("I'm an AI assistant at Westside LLC.", "I'm an A I assistant at Westside L L C."),
    ("SMS or a PDF?", "S M S or a P D F?"),
    ("Ms. O’Neil at 100 E. 3rd St., Apt. 2B", "Miz O'Neil at one hundred East third Street, Apartment two B"),
    ("Dr. King lives in St. Louis.", "Doctor King lives in St. Louis."),
    ("14 Oak Dr. and 18 Sunset Blvd.", "fourteen Oak Drive and eighteen Sunset Boulevard."),
    ("Email sam_lee+tag07@mail.io", "Email sam underscore lee plus tag zero seven at mail dot io"),
    ("call (415) 555-0123 ext. 204", "call four one five, five five five, zero one two three, extension two zero four"),
    ("+14155550123, x112", "one, four one five, five five five, zero one two three, extension one one two"),
    ("555.555.0000", "five five five, five five five, zero zero zero zero"),
    ("ticket CL-405-0102", "ticket C L dash four zero five dash zero one zero two"),
    ("Order ID is A4B-0712.", "Order I D is A four B dash zero seven one two."),
    ("case #2026 from 2026", "case number two zero two six from twenty twenty-six"),
    ("confirmation code: 0935", "confirmation code: zero nine three five"),
    ("It ends in 4710.", "It ends in four seven one zero."),
    ("The policy ends in 12 months.", "The policy ends in twelve months."),
    ("Your total is $99, with tax.", "Your total is ninety-nine dollars, with tax."),
    ("$9.49–$20.50/mo", "nine dollars and forty-nine cents to twenty dollars and fifty cents a month"),
    ("$3k-$5k", "three thousand dollars to five thousand dollars"),
    ("-$25 and $.50", "minus twenty-five dollars and fifty cents"),
    ("$0.125", "zero point one two five dollars"),
    ("2026-06-10 at 09:05 AM", "June tenth, twenty twenty-six at nine oh five a.m."),
    ("1/2/2027 or 3/4/26", "January second, twenty twenty-seven or March fourth, twenty twenty-six"),
    ("From 9am–5pm EST.", "From nine a.m. to five p.m. E S T."),
    ("14:15–16:30 or 3–4 PM?", "two fifteen p.m. to four thirty p.m. or three to four p.m.?"),
    ("00:00 to 00:35", "midnight to twelve thirty-five a.m."),
])
def test_spoken(written, said):
    assert spoken(written) == said


def test_voice_cleanup_preserves_contact_details_and_price_ranges():
    from app.voice import clean_for_speech

    assert clean_for_speech("Ticket **#A09** for sam_lee@bright.com, $10–$12. [END]") == (
        "Ticket number A zero nine for sam underscore lee at bright dot com, ten to twelve dollars."
    )
