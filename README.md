# gemedit

Proof-of-concept gemtext editor served over Gemini (Jetforce). Gemini input is
one short line per request (the text goes in the query string; URLs are capped
at 1024 bytes), so a document is edited one paragraph at a time.

- **Paragraph** = one gemtext line (text, heading, link, list item, quote), or a
  whole ```` ``` ```` block. Blank lines aren't paragraphs; each paragraph
  remembers how many follow it, so the file's layout survives edits.
- **View mode** `/view/<doc>`: the page as is, plus a footer link to edit mode.
- **Edit mode** `/edit/<doc>`: an `✏️ ¶n` link under every paragraph. It opens a
  menu: append text (to a code block: append lines), insert a paragraph before
  or after, delete (with a confirmation page). Plus "insert at the beginning".
- Inserted text is raw gemtext (`# `, `=> `, `* `, `> `, ```` ``` ````); input with
  several lines becomes several paragraphs. Inserting list items, links or quotes
  next to the same kind leaves no blank line between them.
- Action URLs carry a short hash of the file (`/edit/<doc>/<hash>/<n>/…`). If
  the file changed since the page was loaded, the action is refused, so stale
  pages and history never edit the wrong paragraph.
- Viewing is open. Editing needs a client certificate; set `GEMEDIT_EDITORS`
  to a comma-separated list of fingerprints (`SHA256:…`, see `/whoami`) to
  allow only those.

## Run

```sh
uv sync
GEMEDIT_DOCS=docs .venv/bin/python app.py      # gemini://localhost:1968/
```

Env: `GEMEDIT_DOCS` (directory of `<name>.gmi`, default `docs`), `PORT` (1968),
`HOST`, `GEMEDIT_HOSTNAME` (localhost), `GEMEDIT_CERT`/`GEMEDIT_KEY` (without
them Jetforce makes a throwaway self-signed certificate), `GEMEDIT_EDITORS`.

`test/gemget.py URL [--cert]` is a tiny client for poking at it (makes requests to
localhost:1968; `--cert` uses `test/client-*.pem`, made with openssl and not in git).
