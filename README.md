# gemedit

Proof-of-concept gemtext editor served over Gemini (Jetforce). Gemini input is
one short line per request (the text goes in the query string; URLs are capped
at 1024 bytes), so a document is edited one paragraph at a time.

- **Paragraph** = one gemtext line (text, heading, link, list item, quote), or a
  whole ```` ``` ```` block. Blank lines aren't paragraphs; each paragraph
  remembers how many follow it, so the file's layout survives edits.
- **View mode** `/view/<doc>`: the page as is, plus footer links to edit mode and
  to the source: `/source/<doc>` shows the gemtext in a code block (lines starting
  with ```` ``` ```` get one leading space, since gemtext has no escape) and links
  to `/raw/<doc>`, the exact file as `text/plain`.
- **Edit mode** `/edit/<doc>`: an `✏️ ¶n` link under every paragraph. It opens a
  menu: append text (to a code block: append lines), insert a paragraph before
  or after, delete (with a confirmation page). Plus "insert at the beginning".
- **Delete this page** (edit-mode footer, with a confirmation page) moves the file
  to `<docs>/.trash/<doc>-<timestamp>.gmi`; move it back to restore it.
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

## Deployment (atom)

**Since 2026-12-03 gemedit.hjalves.dev is no longer routed**: gemedit now runs as
part of [django-gemini](https://github.com/hjalves/django-gemini) at
`gemini://app.hjalves.dev/gemedit/`, open to anyone with a client certificate.
`gemedit.service` still runs on :1968, but NPM's SNI router doesn't send anything
to it. The rest of this section describes the setup as it was.

`gemini://gemedit.hjalves.dev/` runs on atom as the **user** service
`gemedit.service` of `dk`, listening on :1968. NPM's Gemini SNI router on :1965
(`/srv/nginx-proxy-manager/data/nginx/custom/stream.conf`, see hjalves/gemini-capsule)
sends `gemedit.hjalves.dev` there. DNS: `gemedit.hjalves.dev` is a DNS-only
CNAME to home (Cloudflare's proxied wildcard can't carry Gemini).

`deploy/install.sh` (from this repo, on a machine that can `ssh dk@atom`) copies
the app to `~/apps/gemedit`, installs `deploy/gemedit.service` into
`~/.config/systemd/user/`, runs `sync.sh` (uv, own CPython in `.python/`) and
restarts the service. On the first run it also creates:

- `cert.pem` / `key.pem`: self-signed for gemedit.hjalves.dev, valid ~100 years.
  Clients trust it on first use, so **keep these files** (they're in the nightly
  restic backup and the hjalves/atom snapshot). SHA-256:
  `15:89:B1:5F:09:D6:BD:59:0E:76:00:31:87:E6:37:DC:FE:6A:F9:6F:F9:58:22:C8:83:8D:6A:EA:A5:59:4F:C0`
- `editors.env`: `GEMEDIT_EDITORS=` (empty, so nobody may edit). Put the
  fingerprints from `/whoami` there, comma-separated, then
  `systemctl --user restart gemedit`.
- `data/docs/welcome.gmi` if there are no documents yet.

The documents are in `~/apps/gemedit/data/docs/` (backed up nightly with the rest
of `/home/dk`). Logs: `journalctl --user -u gemedit`.
