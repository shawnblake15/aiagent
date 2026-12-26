"""Turn whatever the owner uploads into leads (CSV, Excel) or knowledge text (TXT, MD, PDF, Word)."""
import csv
import io
import json
import re
import subprocess
import sys
import time
import zipfile
from collections import Counter

from . import config, phones

# Header names we recognise, lower-cased with punctuation removed. Georgian and Russian included. A phone column with another
# name is found by what is in it, so names that could be anything, like "number", are left out.
FIELDS = {
    "name": {"name", "full name", "fullname", "client", "client name", "customer", "customer name", "contact", "contact name",
             "contact person", "lead", "lead name", "სახელი", "სახელი გვარი", "სახელი და გვარი", "имя", "фио", "клиент"},
    "first": {"first name", "firstname", "first", "given name", "forename"},
    "last": {"last name", "lastname", "last", "surname", "family name", "გვარი", "фамилия"},
    "phone": {"phonenumber", "ტელეფონის ნომერი", "номер телефона"},
    "email": {"e mail", "ელფოსტა", "почта"},
    "company": {"company", "company name", "business", "business name", "organisation", "organization", "კომპანია", "компания"},
    "notes": {"notes", "note", "comment", "comments", "description", "details", "შენიშვნა", "კომენტარი", "комментарий",
              "заметки"},
}
# One of these words is enough, as in "Home phone" or "Mobile no."
WORDS = {"phone": {"phone", "mobile", "cell", "cellphone", "telephone", "tel", "whatsapp", "ტელეფონი", "მობილური", "телефон",
                   "мобильный"},
         "email": {"email", "mail"}}
# A column like this, or a cell that says so in any column, means that the person must never be called.
NEVER = {"do not call", "donotcall", "don t call", "dnc", "do not contact", "opt out", "opted out", "optout"}
_AROUND = {"is", "on", "in", "the", "national", "list", "registry", "flag", "status", "date"}
_NO = {"", "-", "no", "n", "false", "0", "none", "na", "n a", "clean", "clear", "ok"}
TIME_LIMIT_S = 60
SAMPLE = 300               # rows that decide which column is which


class Unusable(ValueError):
    """Tells the user what is wrong with the file."""


# ---------------------------------------------------------------------------- a process of its own
def load(filename, data: bytes, country="US"):
    """Read a list of people: (leads, problems in plain words, {field: the column it came from}). Raises ValueError with a sentence
    for the user. A big file takes seconds, so call it in a thread."""
    r = _apart("leads", filename, data, country)
    return r["leads"], r["problems"], r["columns"]


def extract_text(filename, data: bytes):
    """The text of a document. Raises ValueError with a sentence for the user. Call it in a thread."""
    return _apart("text", filename, data)["text"]


def _apart(job, filename, data, country=""):
    """Work through the file in another process. In this one it would hold up the live calls, and some files never come to an end."""
    try:
        p = subprocess.run([sys.executable, "-m", "app.importer", job, filename, country], input=data, capture_output=True, cwd=config.ROOT,
                           timeout=TIME_LIMIT_S, creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    except subprocess.TimeoutExpired:
        raise Unusable("That file takes too long to read. Split it into smaller files and upload them one by one.") from None
    out = {"leads": [], "problems": [], "columns": {}}
    for line in io.BytesIO(p.stdout):          # in small pieces with a pause, so that the event loop gets its turn
        for k, v in json.loads(line).items():
            if isinstance(v, list):
                out[k] += v
            else:
                out[k] = v
        time.sleep(0.001)
    if "error" in out or p.returncode:
        if p.stderr:
            print(f"[import] {filename}: {p.stderr.decode(errors='replace')[-600:]}", flush=True)
        raise Unusable(out.get("error") or UNREADABLE[job])
    return out


UNREADABLE = {"leads": "That file couldn't be read. Save it as .xlsx or CSV and upload it again.",
              "text": "That file couldn't be read. Save it as a TXT or PDF and upload it again."}


def _main():
    job, filename, country = sys.argv[1:]
    data = sys.stdin.buffer.read()

    def out(**d):
        sys.stdout.buffer.write(json.dumps(d).encode() + b"\n")
    try:
        if job == "text":
            return out(text=_text(filename, data))
        leads, problems, columns = read_leads(filename, data, country)
        for i in range(0, max(len(leads), len(problems)), 200):
            out(leads=leads[i:i + 200], problems=problems[i:i + 200])
        out(columns=columns)
    except Unusable as e:
        out(error=str(e))
    except Exception as e:
        print(repr(e), file=sys.stderr)
        out(error=UNREADABLE[job])


# ---------------------------------------------------------------------------- lists
def read_sheets(filename, data):
    """[(sheet name, rows of texts)]"""
    if data[:4] == b"PK\3\4":
        import openpyxl
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(f.file_size for f in z.infolist()) > 500_000_000:
                raise Unusable("That workbook is too large. Split it into smaller files and upload them one by one.")
        sheets = []
        for ws in openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets:
            ws.reset_dimensions()          # some programs write a wrong size into the file, and rows would be missing
            sheets.append((ws.title, [["" if v is None else str(v).strip().removesuffix(" 00:00:00") for v in r]
                                      for r in ws.iter_rows(values_only=True)]))
        return sheets
    if filename.lower().endswith(".xls"):
        raise Unusable("Old .xls files aren't supported. Save it as .xlsx or CSV and upload again.")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16")
    elif b"\0" in data:
        raise Unusable("That isn't a list. Upload a CSV or .xlsx file.")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
            if re.search("[À-ÿ]{4}", text):         # no Western word looks like that: it is Russian
                text = data.decode("cp1251", errors="replace")
    # The character that is there equally often in most lines. Commas in names and notes come and go.
    counts = {d: Counter(line.count(d) for line in text.splitlines()[:20] if d in line).most_common(1) for d in "\t;|,"}
    delim = max(counts, key=lambda d: [(lines, n) for n, lines in counts[d]])
    csv.field_size_limit(len(text) + 1)            # a quotation mark that is never closed makes one cell of the rest, see _swallowed
    return [("", [[c.strip() for c in r] for r in csv.reader(io.StringIO(text, newline=""), delimiter=delim)])]


def read_leads(filename, data, country):
    sheets = [(name, rows) for name, rows in read_sheets(filename, data) if any(map(any, rows))]
    if not sheets:
        return [], ["The file is empty."], {}
    leads, problems, columns = [], [], {}
    for name, rows in sheets:
        found = parse_rows(rows, country)
        if not found:
            problems.append(f"Sheet “{name}” was skipped: there are no phone numbers in it." if len(sheets) > 1 else
                            "No phone column found. Add a header row with a column called Phone.")
            continue
        leads += found[0]
        problems += [f"Sheet “{name}”, row {n}: {p}" if len(sheets) > 1 else f"Row {n}: {p}" for n, p in found[1]]
        columns = {**found[2], **columns}
    return leads, problems, columns


def parse_rows(rows, country):
    """(leads, [(row number, problem)], {field: column}) of one sheet, or None if it has no phone column. It may have no header."""
    width, usual = max(map(len, rows)), Counter(map(len, rows)).most_common(1)[0][0]
    rows = [r + [""] * (width - len(r)) for r in rows]
    first = next((i for i, r in enumerate(rows[:1000]) if any(_phoneness(v, country) for v in r)), None)
    head = _header(rows, first)
    headers = rows[head] if head is not None else [""] * width
    cols = [_field(h) for h in headers]
    start = 0 if head is None else head + 1
    sample = [r for r in rows[start:] if any(r)][:SAMPLE]
    score = [sum(_phoneness(r[i], country) for r in sample) for i in range(width)]
    called = [i for i, f in enumerate(cols) if f == "phone"]
    nums = [i for i in called if score[i]]         # "Phone type" is no phone column
    if not nums:
        best = max((i for i in range(width) if not {"id", "fax"} & set(_words(headers[i]))), key=lambda i: score[i], default=0)
        nums = [best] if score[best] else called
        if not nums:
            return None
        cols[nums[0]] = "phone"
    for i in range(width):
        cells = [r[i] for r in sample if r[i]]
        if cols[i] or not cells:
            continue
        if "email" not in cols and sum("@" in c for c in cells) * 2 > len(cells):
            cols[i] = "email"
        elif not {"name", "first", "last"} & set(cols) and sum(not re.search(r"[\d@]", c) for c in cells) * 2 > len(cells):
            cols[i] = "name"
        elif head is None:
            cols[i] = "notes"

    leads, problems = [], []
    for n, r in enumerate(rows[start:], start + 1):
        if not any(r):
            continue
        if any(_swallowed(v, usual, country) for v in r if "\n" in v):
            problems.append((n, "a quotation mark (\") opens here and is never closed, so the rows after it are missing. "
                                "Remove it and upload the list again."))
            continue
        found = [(i, p) for i in nums if (p := _number(r[i], country))]
        if not found:
            problems.append((n, _why(next((r[i] for i in nums if r[i]), ""))))
            continue
        d = {"name": "", "phone": found[0][1], "email": "", "company": "", "notes": "", "tz": phones.zone(found[0][1]),
             "extra": {headers[i][:40]: p for i, p in found[1:] if headers[i]}}
        whole = {"first": "", "last": ""}
        for f, h, v in zip(cols, headers, r):
            if not v or f == "phone":
                continue
            if f == "notes":
                d["notes"] = f"{d['notes']}; {v}".strip("; ")[:2000]
            elif f in whole:
                whole[f] = whole[f] or v
            elif f and not d[f]:
                d[f] = v
            elif h:
                d["extra"][h[:40]] = v[:200]
        if any(map(_never, headers, r)):
            d["dnc"] = True
        d["name"] = (d["name"] or whole["first"])[:120]
        if whole["last"].lower() not in d["name"].lower():
            d["name"] = f"{d['name']} {whole['last']}".strip()[:120]
        d["name"] = d["name"] or d["phone"]
        leads.append(d)
    columns = {}
    for i, f in enumerate(cols):
        if f and (f != "phone" or i in nums):
            f = "name" if f in ("first", "last") else f
            columns[f] = ", ".join(filter(None, (columns.get(f), headers[i] or f"Column {i + 1}")))
    return leads, problems, columns


def _header(rows, first):
    """The header is above the first phone number, maybe under a title: the row with most names we know. Without any, a single row
    above the first number is one too. More than that are people whose numbers are missing."""
    above = [i for i, r in enumerate(rows[:20 if first is None else min(first, 20)]) if any(r)]
    known = {i: sum(map(bool, map(_field, rows[i]))) for i in above}
    best = max(above, key=known.get, default=None)
    if best is None or known[best]:
        return best
    return best if first is not None and len(above) == 1 and not any(re.search(r"(\d\W*){5}", v) for v in rows[best]) else None


def _words(header):
    return re.sub(r"[\W_]+", " ", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", header)).lower().split()


def _field(header):
    words = _words(header)
    return next((f for f, names in FIELDS.items() if " ".join(words) in names), None) or \
        next((f for f, some in WORDS.items() if some & set(words)), None)


def _never(header, cell):
    title, says = " ".join(w for w in _words(header) if w not in _AROUND), " ".join(_words(cell)) or cell
    return says in NEVER or title in NEVER and says not in _NO


def _phoneness(cell, country):
    """How much a cell looks like a phone number. A + counts most, then brackets and spaces: customer numbers have neither."""
    if phones.SHORTENED.fullmatch(cell):
        return 1
    return bool(phones.normalize(cell, country)) and 1 + 2 * cell.startswith(("+", "00")) + bool(re.search(r"\d[ ()./-]+\d", cell))


def _number(cell, country):
    """The first number in a cell. Some have two, like "555-0100 / 555-0101"."""
    return next((p for c in (cell, *re.split(r"[,;/|\n]| or ", cell)) if (p := phones.normalize(c, country))), "") if cell else ""


def _swallowed(cell, width, country):
    """Whether there are whole rows of `width` columns in this cell."""
    rows = [re.split(r"[\t;|,]", line) for line in cell.split("\n")[1:]]
    return any(len(r) >= width and any(phones.normalize(v, country) for v in r) for r in rows)


def _why(cell):
    if not cell:
        return "no phone number"
    if phones.SHORTENED.fullmatch(cell):
        return (f"Excel shortened this number to {cell}, so digits are missing. Format the phone column as Text in Excel and export "
                "the list again.")
    if len(re.sub(r"\D", "", cell)) >= 7 and not cell.startswith(("+", "00")):
        return f"“{cell[:60]}” can't be called like this. Write it with + and its country code."
    return f"“{cell[:60]}” is not a phone number"


# ---------------------------------------------------------------------------- documents
def _text(filename, data):
    name = filename.lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader
        text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
    elif name.endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo("word/document.xml").file_size > 30_000_000:
                raise Unusable("That document is too large.")
            xml = z.read("word/document.xml").decode("utf-8")
        xml = re.sub(r"</w:p>|<w:br/>", "\n", xml)
        text = re.sub(r"<[^>]+>", "", xml)
        for a, b in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&")):
            text = text.replace(a, b)
    elif name.endswith((".txt", ".md", ".csv")):
        text = data.decode("utf-8-sig", errors="replace")
    else:
        raise Unusable("Upload a TXT, MD, PDF or DOCX file.")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if not text:
        raise Unusable("No text found in that file. Scanned PDFs need to be converted to text first.")
    return text


if __name__ == "__main__":
    _main()
