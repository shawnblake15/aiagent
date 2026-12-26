"""Phone numbers, the database (upgrades, do-not-call list, restarts, statistics) and reading lists of leads. Needs no GPU."""
import datetime as dt
import io
import json
import random
import re
import sqlite3
import threading
import time
import zipfile

import openpyxl
import pytest

from app import config, importer, phones
from app.db import DB, SCHEMA, STYLE, check_password, hash_password, normalize_phone, phone_key


@pytest.fixture
def db(tmp_path):
    return DB(tmp_path / "t.db")


# ---------------------------------------------------------------------------- phone numbers
@pytest.mark.parametrize("raw,country,want", [
    ("+995 555 12-34-56", "US", "+995555123456"), ("00995555123456", "US", "+995555123456"), ("+44 (0)20 7946 0958", "US", "+442079460958"),
    ("(212) 555-0123", "US", "+12125550123"), ("212.555.0123", "US", "+12125550123"), ("011 995 555 123456", "US", "+995555123456"),
    ("555 12 34 56", "GE", "+995555123456"), ("0555 12 34 56", "GE", "+995555123456"), ("8 (916) 123-45-67", "RU", "+79161234567"),
    # Excel: the + is gone, or the number has become a decimal
    ("995555123456", "US", "+995555123456"), ("995 555 12 34 56", "US", "+995555123456"), ("995555123456.0", "US", "+995555123456"),
    (995555123456, "US", "+995555123456"), (995555123456.0, "US", "+995555123456"), ("12125550123", "GE", "+12125550123"),
    # extensions and words around it
    ("(212) 555-0123 x12", "US", "+12125550123"), ("+1 212 555 0123 ext. 89", "US", "+12125550123"),
    ("+995 555 12 34 56 mob", "US", "+995555123456"), ("Nino (home): +995 555 123456", "US", "+995555123456"),
    # a range the library doesn't know, but written with its country code
    ("+1 555 123 4567", "US", "+15551234567"),
    # never to be dialled
    ("9.95555E+11", "US", ""), ("9,95555E+11", "US", ""), ("1.5551234567E+10", "US", ""), ("2025-12-01", "DK", ""),
    ("2025-12-01 00:00:00", "US", ""), ("12/25/2025", "US", ""), ("01.12.2025", "DE", ""), ("ID 20251234", "US", ""),
    ("617-555-01234", "US", ""), ("4111 1111 1111 1111", "US", ""), ("555 12 34 56", "US", ""), ("+1 555 1234", "US", ""),
    ("hello", "US", ""), ("123", "US", ""), ("", "US", ""), (None, "US", "")])
def test_normalize(raw, country, want):
    assert phones.normalize(raw, country) == want


def test_same_number():
    same = [("+995555123456", "+995555123456"), ("+995555123456", "995555123456"), ("+995555123456", "555123456"),
            ("+995555123456", "0555123456"), ("+15551234567", "5551234567"), ("+442079460958", "02079460958")]
    other = [("+995555123456", "+995555123457"), ("+995555123456", "+15555123456"), ("+12125550123", "+212125550123"),
             ("+12125550123", "5550123"), ("+15551234567", "5551234568"), ("5550123", "")]
    assert all(phones.same(a, b) and phones.same(b, a) for a, b in same)
    assert not any(phones.same(a, b) or phones.same(b, a) for a, b in other)


def test_phone_text_and_time():
    assert [phones.text(p) for p in ("+995555123456", "5551234567", "")] == ["+995 555 12 34 56", "5551234567", ""]
    zones = {"+995555123456": "Asia/Tbilisi", "+12125550123": "America/New_York", "+13105550123": "America/Los_Angeles",
             "+18005550199": "America/New_York", "+442079460958": "Europe/London", "5551234567": "", "": ""}
    assert {p: phones.zone(p) for p in zones} == zones
    assert phones.local_time("") == "" and re.fullmatch(r"\d\d:\d\d", phones.local_time("Asia/Tbilisi"))
    assert phone_key("+995 555 12 34 56") == normalize_phone("+995 555 12 34 56") == "+995555123456" and phone_key("555-1234") == "5551234"


# ---------------------------------------------------------------------------- new and old databases
def old_database(path):
    """The tables as they were before this version. Everything newer is added when the database opens."""
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


def test_new_installation(db):
    s = db.settings()
    assert (s["disclose_ai"], s["country"], s["hours_local"], s["max_per_day"]) == (True, "US", True, 3)
    assert (s["hours_start"], s["hours_end"], s["hours_days"]) == ("09:00", "19:00", [0, 1, 2, 3, 4, 5])
    expected = {"Jessica": "Maya", "Marcus": "Ben"} if config.VOICE_ENGINE == "voxcpm2" else {"Jessica": "Nora", "Marcus": "Owen"}
    assert {a["name"]: a["voice"] for a in db.q("SELECT * FROM agents")} == expected
    a = db.insert("agents", {"name": "Ana"})
    assert a["style"] == STYLE == {"tempo": 1, "murmurs": 1, "breaths": True, "hesitations": "some", "room": "none"}
    assert (a["voice"], a["voicemail"]) == ("Nora", "")
    assert db.update("agents", a["id"], {"style": {"tempo": 1.1}})["style"] == {**STYLE, "tempo": 1.1}
    c = db.insert("calls", {"channel": "phone", "started": 1.0})
    assert c["marks"] == [] and c["trace"] == {"step": 0.25, "c": [], "a": []}
    assert db.save_settings({"country": "GE", "nonsense": 1})["country"] == "GE" and "nonsense" not in db.settings()


def test_old_database(tmp_path):
    """Voices, numbers and the do-not-call list are carried over, once."""
    con = old_database(tmp_path / "t.db")
    for i, voice in enumerate(("af_heart", "am_michael", "bf_emma", "bm_george", "af_bella", "Teddy")):
        con.execute("INSERT INTO agents(id,name,voice,created) VALUES(?,?,?,?)", (f"a{i}", f"Agent {i}", voice, i))
    for i, phone in enumerate(("+995555123456", "995555123457", "2125550123", "555123456", "")):
        con.execute("INSERT INTO leads(id,name,phone,created,updated) VALUES(?,?,?,1,1)", (f"l{i}", f"Lead {i}", phone))
    con.execute("INSERT INTO calls(id,channel,started,ended,outcome,phone) VALUES('c','phone',1,2,'other','2125550123')")
    # 6592234567 is +65 9223 4567 or +1 659 223 4567, and nobody can tell which. 5551234567 looks a bit like a number in Brazil.
    con.executemany("INSERT INTO dnc VALUES(?,'Asked on a call',1)",
                    [("995555000001",), ("2125550199",), ("6592234567",), ("555000002",), ("5551234567",)])
    con.execute("INSERT INTO settings VALUES('hours_end','\"20:00\"')")
    con.commit()
    con.close()
    for _ in range(2):                         # the second time finds nothing to do
        db = DB(tmp_path / "t.db")
        assert [a["voice"] for a in db.q("SELECT voice FROM agents ORDER BY created")] == [
            "Nora", "Owen", "Nora", "Owen", "Nora", "Teddy"]
        leads = db.q("SELECT phone, tz FROM leads ORDER BY id")
        assert [l["phone"] for l in leads] == ["+995555123456", "+995555123457", "+12125550123", "555123456", ""]
        assert [l["tz"] for l in leads] == ["Asia/Tbilisi", "Asia/Tbilisi", "America/New_York", "", ""]
        assert db.get("calls", "c")["phone"] == "+12125550123" and db.get("agents", "a0")["style"] == STYLE
        assert {r["phone"] for r in db.q("SELECT phone FROM dnc")} == {
            "+995555000001", "+12125550199", "6592234567", "555000002", "5551234567"}
        assert all(db.is_dnc(p) for p in ("+995555000001", "(212) 555-0199", "+6592234567", "+16592234567", "+995555000002", "+15551234567"))
        s = db.settings()                      # it keeps calling at the hours it was calling before
        assert (s["hours_start"], s["hours_end"], s["hours_days"]) == ("10:00", "20:00", [0, 1, 2, 3, 4])
    db.save_settings({"country": "GE"})
    assert DB(tmp_path / "t.db").get("leads", "l3")["phone"] == "+995555123456"       # readable now


def test_first_start_takes_over_the_old_json_files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    call = {"id": "c1", "channel": "browser", "started": 1.0, "outcome": "interested", "transcript": [{"role": "user", "text": "Hi", "t": 1}]}
    for name, item in {"agents": {"id": "a1", "name": "Kate", "voice": "af_bella", "created": 1},
                       "leads": {"id": "l1", "name": "Ana", "phone": "(212) 555-0123"}, "calls": call}.items():
        (tmp_path / f"{name}.json").write_text(json.dumps({item["id"]: item}), encoding="utf-8")
    db = DB(tmp_path / "t.db")
    assert [(a["name"], a["voice"]) for a in db.q("SELECT * FROM agents")] == [("Kate", "Nora")]
    assert db.get("leads", "l1")["phone"] == "+12125550123"
    assert (db.get("calls", "c1")["hot"], db.get("calls", "c1")["outcome"]) == (1, "interested")


def test_passwords():
    h = hash_password("correct horse")
    assert check_password("correct horse", h) and not check_password("wrong", h) and h != hash_password("correct horse")


# ---------------------------------------------------------------------------- do-not-call
@pytest.mark.parametrize("country,stored,seen_as", [
    ("US", "+12125550123", ["(212) 555-0123", "2125550123", "1-212-555-0123", "0012125550123", "+1 (212) 555-0123"]),
    ("US", "(212) 555-0123", ["+12125550123", "212.555.0123"]), ("US", "+15551234567", ["(555) 123-4567", "15551234567"]),
    ("GE", "+995555123456", ["555 12 34 56", "0555123456", "995555123456"]), ("GE", "555 12 34 56", ["+995555123456"]),
    ("GB", "+44 20 7946 0958", ["020 7946 0958", "02079460958"]),
    ("US", "+995555123456", ["555 12 34 56", "0555123456"]), ("US", "555 12 34 56", ["+995555123456"])])      # nobody has set the country
def test_do_not_call_however_it_is_written(db, country, stored, seen_as):
    db.save_settings({"country": country})
    assert db.add_dnc(stored, "Asked on a call") == 1
    assert [p for p in seen_as if not db.is_dnc(p)] == [] and db.blocked([*seen_as, "+995599000000", "", None]) == set(seen_as)
    db.remove_dnc(seen_as[0])
    assert not db.is_dnc(stored)


def test_do_not_call_blocks_nobody_else(db):
    db.add_dnc(["+995555123456", "+12125550123"])
    assert db.blocked(["+995555123457", "+995555123450", "+37455123456", "+12125550124", "+13125550123", "+212125550123",
                       "5550123", "123456", ""]) == set()


def test_do_not_call_blocks_every_copy(db):
    for i, p in enumerate(("+12125550123", "2125550123", "+12125550124")):
        db.insert("leads", {"id": f"l{i}", "name": "A", "phone": p})
    assert db.add_dnc("+1 (212) 555-0123", "Asked on a call") == 1 and db.add_dnc("2125550123") == 0
    assert [l["status"] for l in db.q("SELECT status FROM leads ORDER BY id")] == ["do_not_call", "do_not_call", "new"]
    assert db.one("SELECT * FROM dnc")["reason"] == "Asked on a call" and db.add_dnc("") == db.add_dnc([]) == 0
    ana, ben = {"name": "Ana", "phone": "+12125550123", "extra": {"City": "Batumi"}}, {"name": "Ben", "phone": "+12125550199"}
    assert db.add_leads([ana, ben, ben], "January") == {"added": 1, "duplicates": 2, "blocked": 0}
    db.x("DELETE FROM leads")                  # the entry outlives the lead
    assert db.add_leads([ana], "February") == {"added": 1, "duplicates": 0, "blocked": 1}
    l = db.one("SELECT * FROM leads")
    assert (l["status"], l["list"], l["tz"], l["extra"]) == ("do_not_call", "February", "America/New_York", {"City": "Batumi"})


def test_thousands_at_once(db):
    numbers = [f"+1212{i:07}" for i in range(5000)]
    assert db.add_leads([{"name": p, "phone": p} for p in numbers], "Big")["added"] == 5000
    assert db.add_dnc(numbers[:3000], "From a list") == 3000 and db.blocked(numbers) == set(numbers[:3000])
    assert db.one("SELECT COUNT(*) n FROM leads WHERE status='do_not_call'")["n"] == 3000
    assert len(db.fresh([{"name": "", "phone": p} for p in (*numbers, "+995555123456", "+995 555 12 34 56")])) == 1
    for table in ("leads", "dnc"):             # without the index, a long list takes minutes
        plan = db.con.execute(f"""EXPLAIN QUERY PLAN SELECT phone FROM {table}
                                  WHERE substr(phone,-8) IN (SELECT value FROM json_each('[]'))""").fetchall()
        assert f"USING INDEX {table}_tail" in plan[0]["detail"]


def test_threads_write_and_read_together(db):
    """What a call writes must arrive while a list is imported and somebody looks at the statistics."""
    call, errors = db.insert("calls", {"channel": "phone", "started": 1.0})["id"], []

    def run(work):
        try:
            work()
        except Exception as e:
            errors.append(e)
    jobs = [lambda: db.add_leads([{"name": "A", "phone": f"+1212{i:07}"} for i in range(4000)], "One"),
            lambda: db.add_dnc([f"+1312{i:07}" for i in range(2000)]), lambda: [db.stats(7) for _ in range(20)]]
    threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
    for t in threads:
        t.start()
    n = 0
    while any(t.is_alive() for t in threads):
        n += 1
        db.update("calls", call, {"transcript": [{"role": "user", "text": str(n), "t": 1.0}]})
        assert db.get("calls", call)["transcript"][0]["text"] == str(n)
        time.sleep(0.002)
    assert not errors and n > 20
    assert (db.one("SELECT COUNT(*) n FROM leads")["n"], db.one("SELECT COUNT(*) n FROM dnc")["n"]) == (4000, 2000)


# ---------------------------------------------------------------------------- restarts
def test_restart(tmp_path):
    """The app is gone in the middle of everything. Who said something is not called again; who heard nothing may be."""
    db, now = DB(tmp_path / "t.db"), time.time()
    hello = [{"role": "agent", "text": "Hi, is this Ana?", "t": 0.5}]
    both = [*hello, {"role": "user", "text": "Never call me again!", "t": 42.4}]
    machine = [{"t": 3.0, "kind": "voicemail", "text": "An answering machine picked up"}]
    camp = db.insert("campaigns", {"name": "C", "agent_ids": [], "line": "phone", "concurrency": 5, "max_attempts": 1, "status": "running"})["id"]
    cases = {      # lead: the call as the crash left it, then the call, its lead and its place in the campaign after the restart
        "spoke": (("live", both, []), "pending", "calling", "calling"),
        "no summary yet": (("pending", both, []), "pending", "calling", "calling"),
        "silent, no summary yet": (("pending", hello, []), "pending", "calling", "calling"),
        "answering machine": (("live", hello, machine), "pending", "calling", "calling"),
        "only we spoke": (("live", hello, []), "no_response", "no_answer", "pending"),
        "still ringing": (None, None, "no_answer", "pending"),
        "finished": (("not_interested", both, []), "not_interested", "not_interested", "done")}
    for name, (call, *_) in cases.items():
        done = name == "finished"
        db.insert("leads", {"id": name, "name": name, "phone": "", "status": "not_interested" if done else "calling", "attempts": 2})
        db.x("INSERT INTO campaign_leads(campaign_id,lead_id,pos,state,attempts,status0) VALUES(?,?,0,?,1,'no_answer')",
             (camp, name, "done" if done else "calling"))
        if call:
            over = {} if call[0] == "live" else {"ended": now + 60, "duration": 60, "end_reason": "caller hung up"}
            db.insert("calls", {"id": name, "lead_id": name, "campaign_id": camp, "channel": "phone", "started": now, "outcome": call[0],
                                "transcript": call[1], "marks": call[2], **over})
    db.insert("leads", {"id": "by hand", "name": "x", "status": "calling", "attempts": 1})
    db.insert("leads", {"id": "promised", "name": "x", "status": "calling", "attempts": 1, "callback_ts": now})
    db.insert("calls", {"id": "test in the browser", "channel": "browser", "started": now, "outcome": "live", "transcript": both})
    for _ in range(2):                         # it may crash again before the summaries are written
        db = DB(tmp_path / "t.db")
        for name, (_, outcome, status, place) in cases.items():
            c, l, row = db.get("calls", name), db.get("leads", name), db.one("SELECT * FROM campaign_leads WHERE lead_id=?", (name,))
            assert (c and c["outcome"], l["status"], row["state"]) == (outcome, status, place), name
            assert (l["attempts"], row["attempts"]) == ((1, 0) if place == "pending" else (2, 1)), name
    c = db.get("calls", "spoke")
    assert (c["duration"], round(c["ended"] - now, 1), c["end_reason"], c["summary"]) == (42, 42.4, "app restarted", "")
    assert db.get("calls", "no summary yet")["end_reason"] == "caller hung up"
    assert db.get("calls", "test in the browser")["outcome"] == "pending"
    assert db.get("calls", "only we spoke")["summary"] == "The app was restarted before anybody spoke."
    assert (db.get("leads", "by hand")["status"], db.get("leads", "promised")["status"]) == ("new", "callback")
    c = db.get("campaigns", camp)
    assert (c["status"], c["problem"]) == ("paused", "The app was restarted. Press Resume to carry on.")


# ---------------------------------------------------------------------------- lists of leads
def read(text, country="US", name="list.csv"):
    return importer.read_leads(name, text if isinstance(text, bytes) else text.encode(), country)


def workbook(**sheets):
    wb, b = openpyxl.Workbook(), io.BytesIO()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    wb.save(b)
    return b.getvalue()


def test_import_known_headers():
    leads, problems, columns = read("First Name;Last Name;Mobile;E-mail;Budget;Notes\n"
                                    "Nino;Beridze;+995 555 12 34 56;n@x.ge;500;solar, \"big\" roof\nX;Y;bad;;1;\n")
    assert leads == [{"name": "Nino Beridze", "phone": "+995555123456", "email": "n@x.ge", "company": "", "notes": 'solar, "big" roof',
                      "tz": "Asia/Tbilisi", "extra": {"Budget": "500"}}]
    assert problems == ["Row 3: “bad” is not a phone number"]
    assert columns == {"name": "First Name, Last Name", "phone": "Mobile", "email": "E-mail", "notes": "Notes"}


@pytest.mark.parametrize("column,cells,never", [
    ("Do Not Call", ["Yes", "no", "", "X", "FALSE", "0", "1"], [0, 3, 6]), ("DNC", ["Y", "N", "TRUE", "n/a", "-", "None"], [0, 2]),
    ("National DNC list?", ["y", "clean"], [0]), ("Opted out", ["2025-01-03", ""], [0]), ("do_not_contact", ["true", "false"], [0]),
    ("Status", ["do_not_call", "Do Not Call", "DNC", "new", "callback"], [0, 1, 2]), ("Notes", ["Don't call!", "Don't call before noon"], [0]),
    # these are about something else
    ("Email opt out", ["yes", "no"], []), ("DNC scrubbed", ["yes", "yes"], []), ("Call", ["no", "yes"], [])])
def test_import_people_who_must_not_be_called(column, cells, never):
    leads, problems, _ = read(f"Name,Phone,{column}\n" + "".join(f"Ana {i},+1212555010{i},{c}\n" for i, c in enumerate(cells)))
    assert [i for i, l in enumerate(leads) if l.get("dnc")] == never and len(leads) == len(cells) and not problems


@pytest.mark.parametrize("text,country,names,numbers,column", [
    # a date, a customer id or a row number is no phone number, wherever it stands
    ("2025-12-01,Maria Lopez,+15551234567\n2025-12-02,Tom,+15557654321\n", "US", ["Maria Lopez", "Tom"], ["+15551234567", "+15557654321"],
     "Column 3"),
    ("20001234,Maria,+15551234567\n20001235,Tom,+15557654321\n", "DK", ["Maria", "Tom"], ["+15551234567", "+15557654321"], "Column 3"),
    ("2025120001,Maria,(212) 555-0123\n2025120002,Tom,(212) 555-0124\n", "US", ["Maria", "Tom"], ["+12125550123", "+12125550124"], "Column 3"),
    ("Number,Name,Phone\n20251234,Maria,+15551234567\n", "DK", ["Maria"], ["+15551234567"], "Phone"),
    ("ნომერი,სახელი,ტელეფონი\n1,გიორგი,+995555123456\n", "US", ["გიორგი"], ["+995555123456"], "ტელეფონი"),
    # names of columns that we don't know, a phone column with nothing in it, or no header at all
    ("Nombre;Teléfono;Fax\nMaría;+34612345678;+34912345678\n", "US", ["María"], ["+34612345678"], "Teléfono"),
    ("Numbers\n+15551234567\n(212) 555-0100\n", "US", ["+15551234567", "+12125550100"], ["+15551234567", "+12125550100"], "Numbers"),
    ("Name,Phone,Contact no\nAna,n/a,+12125550100\nBen,,+12125550101\n", "US", ["Ana", "Ben"], ["+12125550100", "+12125550101"], "Contact no"),
    # other languages, and the encodings that Excel uses for them
    ("სახელი,ტელეფონი\nგიორგი,555123456\n".encode("utf-8-sig"), "GE", ["გიორგი"], ["+995555123456"], "ტელეფონი"),
    ("Имя;Телефон\nМария;+79161234567\n".encode("cp1251"), "US", ["Мария"], ["+79161234567"], "Телефон"),
    ("Name\tPhone\nНино\t+995555123456\n".encode("utf-16"), "US", ["Нино"], ["+995555123456"], "Phone"),
    # titles above the header, and commas that separate nothing
    ("Leads December 2025,,\nName,Phone,Notes\nMaria,+15551234567,x\n", "US", ["Maria"], ["+15551234567"], "Phone"),
    ("Lopez, Maria;+15551234567;red, blue, green\nReed, Tom;+15557654321;x\n", "US", ["Lopez, Maria", "Reed, Tom"],
     ["+15551234567", "+15557654321"], "Column 2"),
    # the first number that works
    ("Name,Phone,Mobile\nMaria,n/a,+15551234567\nTom,-,+15557654321\nAnn,+12125550100,\n", "US", ["Maria", "Tom", "Ann"],
     ["+15551234567", "+15557654321", "+12125550100"], "Phone, Mobile"),
    ("Name;Phone\nA;+15551234567 / +15557654321\nB;212-555-0100 or 212-555-0101\n", "US", ["A", "B"], ["+15551234567", "+12125550100"], "Phone")])
def test_import_finds_the_right_columns(text, country, names, numbers, column):
    leads, problems, columns = read(text, country)
    assert ([l["name"] for l in leads], [l["phone"] for l in leads], columns["phone"], problems) == (names, numbers, column, [])


def test_import_says_what_it_leaves_out():
    _, problems, _ = read("Name,Phone\nA,9.95555E+11\n\nB,\nC,617-555-01234\nD,+995 555 12\nE,+15551234567\n")
    assert problems == ["Row 2: Excel shortened this number to 9.95555E+11, so digits are missing. Format the phone column as Text in Excel "
                        "and export the list again.", "Row 4: no phone number",
                        "Row 5: “617-555-01234” can't be called like this. Write it with + and its country code.",
                        "Row 6: “+995 555 12” is not a phone number"]
    assert read("Maria,n/a\nTom,none\nAnn,+12125550100\n")[1] == ["Row 1: “n/a” is not a phone number", "Row 2: “none” is not a phone number"]
    assert read("") == ([], ["The file is empty."], {}) and read(",,\n,,\n")[1] == ["The file is empty."]
    assert read("Name,City\nA,B\n") == ([], ["No phone column found. Add a header row with a column called Phone."], {})
    leads, problems, _ = read("Name,Phone\n" + "\n".join(f"Customer {i},{995555000000 + i * 997:.5E}" for i in range(500)))
    assert leads == [] and len(problems) == 500


@pytest.mark.parametrize("note,read_after", [("ok", 0), ('"ok, fine"', 8996)])      # the end of the file ends it, or the next quotation mark
def test_import_notices_a_quotation_mark_that_is_never_closed(note, read_after):
    rows = [f"C{i},+1212{i:07},{note}" for i in range(9000)]
    rows[2] = 'C2,+12120000002,"a 5 ft panel'
    leads, problems, _ = read("Name,Phone,Notes\n" + "\n".join(rows))
    assert len(leads) == 2 + read_after and problems == ["Row 4: a quotation mark (\") opens here and is never closed, so the rows after it "
                                                         "are missing. Remove it and upload the list again."]


def test_import_notes():
    assert read("Maria Lopez, +15551234567, solar\nTom, +15557654321,\n")[0][0]["notes"] == "solar"          # there is no header
    leads, problems, _ = read('Name,Phone,Notes\nA,+12125550100,"Tuesday, or\nWednesday, after 6\nhusband +12125550199"\n')
    assert leads[0]["notes"].count("\n") == 2 and not problems


def test_import_long_notes_take_no_time():
    t = time.perf_counter()
    assert len(read("Phone,Remarks\n" + "\n".join(f"+1212{i:07},{'solar roof ' * 2000}5" for i in range(30)))[0]) == 30
    assert time.perf_counter() - t < 3


def test_import_workbook():
    book = workbook(Tbilisi=[["Name", "Phone"], ["Ana", 995555123456], ["Bad", 12]], Notes=[["Remember to call"]], Empty=[],
                    Batumi=[["Phone", "Name", "Since"], ["+995555123457", "Gio", dt.datetime(2025, 12, 1)]])
    leads, problems, _ = read(book, name="regions.xlsx")
    assert [(l["name"], l["phone"]) for l in leads] == [("Ana", "+995555123456"), ("Gio", "+995555123457")]
    assert leads[1]["extra"] == {"Since": "2025-12-01"}
    assert problems == ["Sheet “Tbilisi”, row 3: “12” is not a phone number", "Sheet “Notes” was skipped: there are no phone numbers in it."]
    # Some programs write a wrong size into the file, which must not cut anything off.
    whole = zipfile.ZipFile(io.BytesIO(workbook(A=[["Name", "Phone"], *([f"L{i}", f"+99555500{i:04}"] for i in range(5))])))
    cut = io.BytesIO()
    with zipfile.ZipFile(cut, "w") as z:
        for n in whole.namelist():
            z.writestr(n, re.sub(rb'<dimension ref="[^"]+"', b'<dimension ref="A1"', whole.read(n)))
    assert len(read(cut.getvalue(), name="crm.xlsx")[0]) == 5


def test_import_runs_on_its_own(monkeypatch):
    """The way the server calls it: another process, no row limit, and a sentence for whatever goes wrong."""
    rows = "\n".join(f"C{i},+1212{i:07}" for i in range(60_000))
    leads, problems, columns = importer.load("სია.csv", f"Name,Phone\n{rows}\nX,bad\n".encode(), "US")
    assert len(leads) == 60_000 and leads[-1]["phone"] == "+12120059999" and columns == {"name": "Name", "phone": "Phone"}
    assert problems == ["Row 60002: “bad” is not a phone number"]
    assert importer.load("a.csv", "სახელი;ნომერი\nგიორგი;555123456\n".encode(), "GE")[0][0]["phone"] == "+995555123456"
    for name, data, why in (("photo.jpg", bytes(range(256)) * 9, "isn't a list"), ("a.xls", b"\xd0\xcf\x11\xe0\0", "Old .xls files"),
                            ("a.xlsx", b"PK\3\4rubbish", "couldn't be read")):
        with pytest.raises(ValueError, match=why):
            importer.load(name, data)
    monkeypatch.setattr(importer, "TIME_LIMIT_S", 0.01)
    with pytest.raises(ValueError, match="takes too long"):
        importer.load("a.csv", b"Name,Phone\n")


def test_workbook_that_unpacks_to_gigabytes():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z, z.open("xl/sharedStrings.xml", "w", force_zip64=True) as f:
        for _ in range(51):
            f.write(bytes(10_000_000))
    with pytest.raises(ValueError, match="too large"):
        read(b.getvalue(), name="a.xlsx")


def test_documents():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", "<w:p><w:t>Price &amp; terms</w:t></w:p><w:p><w:t>Two</w:t></w:p>")
    assert importer.extract_text("a.docx", b.getvalue()) == "Price & terms\nTwo"
    assert importer.extract_text("a.txt", "  ფასი  50\n\n\nTwo ".encode()) == "ფასი 50\nTwo"
    for name, data, why in (("a.png", b"x", "Upload a TXT, MD, PDF or DOCX"), ("a.txt", b" ", "No text found"),
                            ("a.pdf", b"%PDF-1.4 broken", "couldn't be read")):
        with pytest.raises(ValueError, match=why):
            importer.extract_text(name, data)


# ---------------------------------------------------------------------------- numbers for the dashboard
def count(calls):
    """What db.today and db.stats should find, one call after the other."""
    up = [c for c in calls if c["duration"]]
    return {"dialed": len(calls), "answered": len(up), "talked": sum(c["outcome"] not in ("voicemail", "no_response", "pending") for c in up),
            "interested": sum(c["hot"] for c in up), "transferred": sum(c["transfer_status"] in ("bridged", "phone") for c in up),
            "won": sum(c["disposition"] == "won" for c in up)}


def replies(calls):
    ms = sorted(c["avg_response_ms"] for c in calls if c["duration"] and c["avg_response_ms"])
    return {"reply_p50": ms[len(ms) // 2] if ms else None, "reply_p95": ms[len(ms) * 95 // 100] if ms else None}


def test_stats(db):
    rnd, now, today = random.Random(7), time.time(), dt.date.today()
    agents = [a["id"] for a in db.q("SELECT id FROM agents")]
    camps = {line: db.insert("campaigns", {"name": line, "agent_ids": agents, "line": line, "concurrency": 1})["id"]
             for line in ("phone", "practice")}
    calls = []
    for i in range(3000):
        up, line = rnd.random() < .4, rnd.choice(("phone", "phone", "practice", "browser"))
        c = {"id": f"c{i}", "agent_id": rnd.choice([*agents, "deleted"]), "agent_name": "Old name", "channel": line,
             "started": now - rnd.random() * 12 * 86400, "campaign_id": rnd.choice([None, camps.get(line)]), "duration": 0, "hot": 0,
             "outcome": rnd.choice(("no_answer", "busy")), "transfer_status": "", "disposition": "", "avg_response_ms": None}
        if up:
            c.update(duration=rnd.randint(1, 300), hot=int(rnd.random() < .3), disposition=rnd.choice(("", "won", "lost")),
                     outcome=rnd.choice(("other", "interested", "voicemail", "no_response", "pending")),
                     transfer_status=rnd.choice(("", "bridged", "phone", "missed")), avg_response_ms=rnd.choice((None, rnd.randint(300, 2000))))
        calls.append(c)
    calls.append({**calls[0], "id": "now", "agent_id": agents[0], "channel": "phone", "started": now, "duration": 0, "outcome": "live"})
    db.many(f"INSERT INTO calls({','.join(calls[0])}) VALUES({','.join('?' * len(calls[0]))})", [tuple(c.values()) for c in calls])
    for c in calls:
        c["at"] = dt.datetime.fromtimestamp(c["started"])

    for days, agent, camp, practice in ((7, "", "", False), (30, "", "", False), (7, "", "", True), (7, agents[0], "", False),
                                        (30, "deleted", camps["phone"], False), (7, "", camps["practice"], False)):
        line = "practice" if practice or camp == camps["practice"] else "phone"
        dates = [today - dt.timedelta(days=i) for i in reversed(range(days))]
        mine = [c for c in calls if c["channel"] == line and c["at"].date() >= dates[0]
                and agent in ("", c["agent_id"]) and camp in ("", c["campaign_id"])]
        s = db.stats(days, agent, camp, practice)
        assert mine and s["funnel"] == count(mine)
        by_day = {d: [c for c in mine if c["at"].date() == d] for d in dates}
        assert s["days"] == [{"day": str(d), **count(some), **replies(some)} for d, some in by_day.items()]
        hours = {}
        for c in mine:
            hours.setdefault((c["at"].weekday(), c["at"].hour), []).append(c)
        assert s["hours"] == [{"weekday": d, "hour": h, **{k: count(some)[k] for k in ("dialed", "answered")}}
                              for (d, h), some in sorted(hours.items())]
        assert s["outcomes"] == {o: sum(c["outcome"] == o for c in mine) for o in {c["outcome"] for c in mine} - {"live", "pending"}}
        assert {a["id"] for a in s["agents"]} == {c["agent_id"] for c in mine}
        assert s["agents"] == sorted(s["agents"], key=lambda a: -a["calls"])
        for a in s["agents"]:
            his = [c for c in mine if c["agent_id"] == a["id"]]
            n = count(his)
            assert a == {"id": a["id"], "name": "Old name" if a["id"] == "deleted" else db.get("agents", a["id"])["name"], "calls": n["dialed"],
                         "talk_min": round(sum(c["duration"] for c in his) / 60), "reply_p50": replies(his)["reply_p50"],
                         **{k: n[k] for k in ("talked", "interested", "transferred", "won")}}

    for i, (when, status) in enumerate(((now, "callback"), (now, "do_not_call"), (now + 2 * 86400, "callback"), (now - 5 * 86400, "callback"))):
        db.insert("leads", {"name": str(i), "phone": "", "callback_ts": when, "status": status})
    mine = [c for c in calls if c["channel"] != "browser" and c["at"].date() == today]
    assert db.today() == {**count(mine), "missed": sum(c["transfer_status"] == "missed" for c in mine), "callbacks_due": 2, **replies(mine)}


def test_stats_of_an_empty_database(db):
    s, zero = db.stats(7), dict.fromkeys(("dialed", "answered", "talked", "interested", "transferred", "won"), 0)
    assert len(s["days"]) == 7 and s["funnel"] == zero and s["hours"] == s["agents"] == [] and s["outcomes"] == {}
    assert db.today() == {**zero, "missed": 0, "callbacks_due": 0, "reply_p50": None, "reply_p95": None}


def test_statistics_indexes(db):
    """With 100,000 calls, the statistics may read nothing but their own indexes, and no other query may be led astray by these."""
    def plan(sql, args=()):
        return " | ".join(r["detail"] for r in db.con.execute("EXPLAIN QUERY PLAN " + sql, args))
    agent, seen = db.one("SELECT id FROM agents")["id"], []
    for id_ in (agent, "deleted"):
        db.insert("calls", {"agent_id": id_, "agent_name": "A", "channel": "phone", "started": time.time(), "duration": 5, "outcome": "other"})
    db.con.set_trace_callback(seen.append)
    db.stats(7)
    db.today()
    db.con.set_trace_callback(None)
    plans = [plan(sql) for sql in seen if "FROM calls" in sql]
    assert len(plans) == 7 and all(re.search("SEARCH calls USING (COVERING )?INDEX stats_", p) and "GROUP BY" not in p for p in plans)
    # the daily limit is looked up on the event loop, before every dial
    limit = plan("SELECT started FROM calls WHERE phone=? AND started>? AND channel='phone' ORDER BY started DESC", ("+12125550123", time.time()))
    assert "calls_phone (phone=? AND started>?)" in limit
    assert "stats_" not in plan("SELECT * FROM calls WHERE agent_id=? AND channel='phone' ORDER BY started DESC LIMIT 40", (agent,))
