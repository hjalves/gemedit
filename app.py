"""gemedit: a paragraph-at-a-time gemtext editor served over Gemini (Jetforce).

Gemini can only send one short line of input per request (status 10, the
text ends up in the query string and the whole URL is capped at 1024 bytes),
so documents are edited one paragraph at a time.

A paragraph is one gemtext line (text, heading, link, list item or quote), or
a whole preformatted block from its opening ``` to its closing ```. Blank
lines are not paragraphs: each paragraph remembers how many blank lines
follow it, so the file keeps its layout.

URLs
  /                          list of documents, create a new one
  /view/<doc>                view mode: the page as is, plus an "edit" footer
  /source/<doc>, /raw/<doc>  the gemtext in a code block / as text/plain
  /edit/<doc>                edit mode: an edit link under every paragraph
  /edit/<doc>/<ver>/<n>      menu for paragraph n (append, insert, delete)
  /edit/<doc>/<ver>/<n>/append|before|after|delete[/yes]
  /edit/<doc>/<ver>/start    insert at the very beginning
  /edit/<doc>/<ver>/delete-page[/yes]   move the page to <docs>/.trash/

<ver> is a short hash of the file. An action whose hash no longer matches the
file (someone else edited it, or a stale page from history) is refused, so a
paragraph number always means the paragraph you saw.

Viewing is open to everyone. Editing needs a client certificate; if
GEMEDIT_EDITORS is set (comma-separated SHA256 fingerprints as shown on
/whoami), only those certificates may edit; set but empty means nobody.
"""
import hashlib
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote

from jetforce import GeminiServer, JetforceApplication, Response, Status

DOCS_DIR = os.environ.get("GEMEDIT_DOCS", "docs")
# Unset: any client certificate may edit (handy locally). Set, even empty: only these.
_editors = os.environ.get("GEMEDIT_EDITORS")
EDITORS = None if _editors is None else {
    f.strip().upper() for f in _editors.split(",") if f.strip()}
NAME_RE = r"[a-z0-9][a-z0-9_-]{0,39}"
GEMTEXT = "text/gemini; charset=utf-8"

app = JetforceApplication()


# --- Document model -------------------------------------------------------

@dataclass
class Para:
    lines: list[str]      # source lines; several only for a preformatted block
    blank_after: int = 1  # blank lines that follow it in the file

    @property
    def is_pre(self):
        return self.lines[0].startswith("```")

    @property
    def closed(self):
        return len(self.lines) > 1 and self.lines[-1].startswith("```")

    @property
    def kind(self):
        line = self.lines[0]
        for prefix, kind in (("```", "pre"), ("=>", "link"), ("###", "h3"), ("##", "h2"),
                             ("#", "h1"), ("* ", "item"), (">", "quote")):
            if line.startswith(prefix):
                return kind
        return "text"


def parse(text):
    """Split gemtext into (leading blank lines, paragraphs)."""
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()                       # trailing newline of the last line
    lead, paras, i = 0, [], 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            if paras:
                paras[-1].blank_after += 1
            else:
                lead += 1
            i += 1
            continue
        if line.startswith("```"):
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            block = lines[i:j + 1]        # includes the closing fence if there is one
            i = j + 1
        else:
            block = [line]
            i += 1
        paras.append(Para(block, blank_after=0))
    return lead, paras


def unparse(lead, paras):
    out = [""] * lead
    for p in paras:
        out += p.lines + [""] * p.blank_after
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n" if out else ""


def joins_tightly(a, b):
    """List items next to list items (and links next to links, quotes next to
    quotes) are usually written without a blank line between them."""
    return a.kind == b.kind and a.kind in ("item", "link", "quote")


def insert_paras(paras, index, new):
    """Insert new paragraphs before paras[index], choosing blank lines between."""
    if not new:
        return
    prev = paras[index - 1] if index > 0 else None
    nxt = paras[index] if index < len(paras) else None
    # Between the new paragraphs keep the spacing as typed; after the last one
    # pick a gap that suits the paragraph that follows.
    last = new[-1]
    last.blank_after = 0 if nxt is None or joins_tightly(last, nxt) else 1
    if prev is not None:
        prev.blank_after = 0 if joins_tightly(prev, new[0]) else max(prev.blank_after, 1)
    paras[index:index] = new


def append_to(para, text):
    if para.is_pre:
        # Add the text as new lines inside the block, before the closing fence.
        new_lines = text.split("\n")
        at = len(para.lines) - 1 if para.closed else len(para.lines)
        para.lines[at:at] = new_lines
    else:
        flat = " ".join(t.strip() for t in text.split("\n") if t.strip())
        sep = "" if para.lines[0].endswith((" ", "\t")) or not para.lines[0] else " "
        para.lines[0] = para.lines[0] + sep + flat


def clean(text):
    """Drop control and other invisible characters (keeping newlines and tabs)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text
                   if ch in "\n\t" or unicodedata.category(ch)[0] != "C").strip("\n")


# --- Storage --------------------------------------------------------------

def doc_path(name):
    return os.path.join(DOCS_DIR, name + ".gmi")


def load(name):
    with open(doc_path(name), encoding="utf-8") as f:
        text = f.read()
    return text, version(text)


def version(text):
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def save(name, lead, paras):
    text = unparse(lead, paras)
    tmp = doc_path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, doc_path(name))   # atomic: readers never see half a file


def list_docs():
    try:
        names = os.listdir(DOCS_DIR)
    except FileNotFoundError:
        return []
    return sorted(n[:-4] for n in names if n.endswith(".gmi") and re.fullmatch(NAME_RE, n[:-4]))


# --- Helpers --------------------------------------------------------------

def page(body):
    return Response(Status.SUCCESS, GEMTEXT, body if body.endswith("\n") else body + "\n")


def as_quote(lines):
    """Show source lines verbatim: quote lines are never parsed as links etc."""
    return "\n".join("> " + line if line else ">" for line in lines)


def snippet(para, width=60):
    text = " ".join(para.lines[1:-1] if para.is_pre else para.lines).strip() or "(empty)"
    return text if len(text) <= width else text[:width - 1] + "…"


def editor_check(request):
    """None if the request may edit, otherwise the response to send."""
    fp = request.environ.get("TLS_CLIENT_HASH")
    if not fp:
        return Response(Status.CLIENT_CERTIFICATE_REQUIRED, "Editing needs a client certificate")
    if EDITORS is not None and fp.upper() not in EDITORS:
        return Response(Status.CERTIFICATE_NOT_AUTHORISED, "This certificate may not edit")
    return None


def open_for_edit(request, doc, ver):
    """Shared start of every edit action: auth, load, version check.
    Returns (error_response, None) or (None, (lead, paras))."""
    if (denied := editor_check(request)):
        return denied, None
    try:
        text, current = load(doc)
    except FileNotFoundError:
        return Response(Status.NOT_FOUND, "No such document"), None
    if ver != current:
        return page(f"# The document changed\n\n"
                    f"{doc}.gmi was edited after you opened that page, so the paragraph "
                    f"numbers in it may be wrong. Nothing was changed.\n\n"
                    f"=> /edit/{doc} Back to edit mode\n"), None
    return None, parse(text)


def get_para(paras, n):
    n = int(n)
    return paras[n - 1] if 1 <= n <= len(paras) else None


INPUT_HINT = ("One line of gemtext. Start it with # ## ### => * > or ``` "
              "for headings, links, list items, quotes or a code block")


# --- Routes ---------------------------------------------------------------

@app.route("", strict_trailing_slash=False)
def index(request):
    lines = ["# gemedit", "",
             "A proof-of-concept gemtext editor that works one paragraph at a time.", ""]
    docs = list_docs()
    lines += [f"=> /view/{d} 📄 {d}.gmi" for d in docs] or ["No documents yet."]
    lines += ["", "=> /new ➕ New document", "=> /whoami 🔑 Your client certificate"]
    return page("\n".join(lines))


@app.route("/new")
def new(request):
    if (denied := editor_check(request)):
        return denied
    if not request.query:
        return Response(Status.INPUT, "Name of the new document (a-z, 0-9, - and _)")
    name = request.query.strip().lower().removesuffix(".gmi")
    if not re.fullmatch(NAME_RE, name):
        return Response(Status.INPUT, "Only a-z, 0-9, - and _, up to 40 characters. Name")
    os.makedirs(DOCS_DIR, exist_ok=True)
    try:
        with open(doc_path(name), "x", encoding="utf-8") as f:
            f.write(f"# {name}\n")
    except FileExistsError:
        pass                                # just open the existing one
    return Response(Status.REDIRECT_TEMPORARY, f"/edit/{name}")


@app.route(f"/view/(?P<doc>{NAME_RE})")
def view(request, doc):
    try:
        text, _ = load(doc)
    except FileNotFoundError:
        return Response(Status.NOT_FOUND, "No such document")
    body = text.rstrip("\n")
    # An unclosed preformatted block would swallow the footer: close it.
    fences = sum(1 for line in body.split("\n") if line.startswith("```"))
    if fences % 2:
        body += "\n```"
    return page(f"{body}\n\n────\n=> /edit/{doc} ✏️ Edit this page\n"
                f"=> /source/{doc} 📜 View page source\n=> / All documents\n")


@app.route(f"/source/(?P<doc>{NAME_RE})")
def source(request, doc):
    try:
        text, _ = load(doc)
    except FileNotFoundError:
        return Response(Status.NOT_FOUND, "No such document")
    # Gemtext has no escape: any line starting with ``` toggles preformatting,
    # even inside a block. Shift those lines by one space so they show as text.
    lines = [" " + line if line.startswith("```") else line
             for line in text.rstrip("\n").split("\n")]
    return page(f"# Source of {doc}.gmi\n\n"
                f"```gemtext source of {doc}.gmi\n" + "\n".join(lines) + "\n```\n\n"
                f"=> /raw/{doc} 📄 Raw file (plain text, exact)\n"
                f"=> /view/{doc} 👁️ Back to the page\n")


@app.route(f"/raw/(?P<doc>{NAME_RE})")
def raw(request, doc):
    try:
        text, _ = load(doc)
    except FileNotFoundError:
        return Response(Status.NOT_FOUND, "No such document")
    return Response(Status.SUCCESS, "text/plain; charset=utf-8", text)


@app.route(f"/edit/(?P<doc>{NAME_RE})")
def edit(request, doc):
    if (denied := editor_check(request)):
        return denied
    try:
        text, ver = load(doc)
    except FileNotFoundError:
        return Response(Status.NOT_FOUND, "No such document")
    lead, paras = parse(text)
    base = f"/edit/{doc}/{ver}"
    out = [f"=> {base}/start ✏️ Insert at the beginning", ""]
    for n, p in enumerate(paras, 1):
        lines = list(p.lines)
        if p.is_pre and not p.closed:
            lines.append("```")             # unclosed block: close it for display
        out += lines
        out.append(f"=> {base}/{n} ✏️ ¶{n}")
        out.append("")
    out += ["────", f"Editing {doc}.gmi ({len(paras)} paragraph{'' if len(paras) == 1 else 's'}).",
            f"=> /view/{doc} 👁️ Done: back to view mode",
            f"=> {base}/delete-page 🗑️ Delete this page"]
    return page("\n".join(out))


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/(?P<n>[0-9]+)")
def para_menu(request, doc, ver, n):
    err, parsed = open_for_edit(request, doc, ver)
    if err:
        return err
    _, paras = parsed
    p = get_para(paras, n)
    if p is None:
        return Response(Status.NOT_FOUND, "No such paragraph")
    base = f"/edit/{doc}/{ver}/{n}"
    append_label = "Append lines to this block" if p.is_pre else "Append text to this paragraph"
    return page(f"# Paragraph {n} of {len(paras)} ({p.kind})\n\n"
                f"{as_quote(p.lines)}\n\n"
                f"=> {base}/append ➕ {append_label}\n"
                f"=> {base}/before ⬆️ Insert a paragraph before\n"
                f"=> {base}/after ⬇️ Insert a paragraph after\n"
                f"=> {base}/delete 🗑️ Delete this paragraph\n\n"
                f"=> /edit/{doc} ↩️ Back to edit mode\n")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/(?P<n>[0-9]+)/append")
def para_append(request, doc, ver, n):
    err, parsed = open_for_edit(request, doc, ver)
    if err:
        return err
    lead, paras = parsed
    p = get_para(paras, n)
    if p is None:
        return Response(Status.NOT_FOUND, "No such paragraph")
    text = clean(request.query)
    if not text:
        what = "Lines to add at the end of the block" if p.is_pre else "Text to add to the end of"
        return Response(Status.INPUT, f"{what} «…{snippet(p, 40)[-40:]}»")
    append_to(p, text)
    save(doc, lead, paras)
    return Response(Status.REDIRECT_TEMPORARY, f"/edit/{doc}")


def do_insert(request, doc, ver, index_of, prompt):
    err, parsed = open_for_edit(request, doc, ver)
    if err:
        return err
    lead, paras = parsed
    index = index_of(paras)
    if index is None:
        return Response(Status.NOT_FOUND, "No such paragraph")
    text = clean(request.query)
    if not text.strip():
        return Response(Status.INPUT, f"{prompt}. {INPUT_HINT}")
    _, new = parse(text)                  # several lines (or a ``` block) become several paragraphs
    if new and new[-1].is_pre and not new[-1].closed:
        new[-1].lines.append("```")       # close a block left open (or typed on one line)
    insert_paras(paras, index, new)
    save(doc, lead, paras)
    return Response(Status.REDIRECT_TEMPORARY, f"/edit/{doc}")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/(?P<n>[0-9]+)/before")
def para_before(request, doc, ver, n):
    return do_insert(request, doc, ver,
                     lambda ps: int(n) - 1 if 1 <= int(n) <= len(ps) else None,
                     f"New paragraph before ¶{n}")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/(?P<n>[0-9]+)/after")
def para_after(request, doc, ver, n):
    return do_insert(request, doc, ver,
                     lambda ps: int(n) if 1 <= int(n) <= len(ps) else None,
                     f"New paragraph after ¶{n}")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/start")
def para_start(request, doc, ver):
    return do_insert(request, doc, ver, lambda ps: 0, "New first paragraph")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/(?P<n>[0-9]+)/delete")
def para_delete(request, doc, ver, n):
    err, parsed = open_for_edit(request, doc, ver)
    if err:
        return err
    _, paras = parsed
    p = get_para(paras, n)
    if p is None:
        return Response(Status.NOT_FOUND, "No such paragraph")
    base = f"/edit/{doc}/{ver}/{n}"
    return page(f"# Delete paragraph {n}?\n\n{as_quote(p.lines)}\n\n"
                f"=> {base}/delete/yes 🗑️ Yes, delete it\n"
                f"=> /edit/{doc} ↩️ No, back to edit mode\n")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/(?P<n>[0-9]+)/delete/yes")
def para_delete_yes(request, doc, ver, n):
    err, parsed = open_for_edit(request, doc, ver)
    if err:
        return err
    lead, paras = parsed
    i = int(n) - 1
    if not 0 <= i < len(paras):
        return Response(Status.NOT_FOUND, "No such paragraph")
    removed = paras.pop(i)
    if i > 0 and i < len(paras):
        # Keep the larger gap so neighbours don't get glued together.
        paras[i - 1].blank_after = (0 if joins_tightly(paras[i - 1], paras[i])
                                    else max(paras[i - 1].blank_after, removed.blank_after, 1))
    save(doc, lead, paras)
    return Response(Status.REDIRECT_TEMPORARY, f"/edit/{doc}")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/delete-page")
def page_delete(request, doc, ver):
    err, parsed = open_for_edit(request, doc, ver)
    if err:
        return err
    _, paras = parsed
    return page(f"# Delete {doc}.gmi?\n\n"
                f"The whole page ({len(paras)} paragraph{'' if len(paras) == 1 else 's'}) "
                f"goes to the trash and disappears from the list.\n\n"
                f"=> /edit/{doc}/{ver}/delete-page/yes 🗑️ Yes, delete the page\n"
                f"=> /edit/{doc} ↩️ No, back to edit mode\n")


@app.route(f"/edit/(?P<doc>{NAME_RE})/(?P<ver>[0-9a-f]+)/delete-page/yes")
def page_delete_yes(request, doc, ver):
    err, _ = open_for_edit(request, doc, ver)
    if err:
        return err
    # Not really deleted: moved to <docs>/.trash/<doc>-<timestamp>.gmi, restore by moving it back.
    trash = os.path.join(DOCS_DIR, ".trash")
    os.makedirs(trash, exist_ok=True)
    os.replace(doc_path(doc), os.path.join(trash, f"{doc}-{time.strftime('%Y%m%d-%H%M%S')}.gmi"))
    return Response(Status.REDIRECT_TEMPORARY, "/")


@app.route("/whoami")
def whoami(request):
    fp = request.environ.get("TLS_CLIENT_HASH")
    if not fp:
        return Response(Status.CLIENT_CERTIFICATE_REQUIRED, "Pick a client certificate")
    may = "yes" if EDITORS is None or fp.upper() in EDITORS else "no"
    return page(f"# Your certificate\n\nName: {request.environ.get('REMOTE_USER') or '(none)'}\n"
                f"Fingerprint: {fp}\nMay edit: {may}\n\n=> / Back\n")


if __name__ == "__main__":
    # Under systemd the certificate and key come in via LoadCredential.
    creds = os.environ.get("CREDENTIALS_DIRECTORY")
    GeminiServer(
        app,
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "1968")),
        hostname=os.environ.get("GEMEDIT_HOSTNAME", "localhost"),
        certfile=os.environ.get("GEMEDIT_CERT") or (creds and os.path.join(creds, "cert.pem")),
        keyfile=os.environ.get("GEMEDIT_KEY") or (creds and os.path.join(creds, "key.pem")),
    ).run()
