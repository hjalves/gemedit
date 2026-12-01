#!/bin/sh
# Deploy gemedit to atom: dk@atom:~/apps/gemedit, user service gemedit.service on :1968.
# Run from the repo root on a machine with SSH access to atom. Safe to rerun.
# Never touches data/ (the documents), cert.pem/key.pem or editors.env once they exist.
set -e
HOST="${HOST:-dk@atom}"
DIR=apps/gemedit
cd "$(dirname "$0")/.."
ssh "$HOST" "mkdir -p $DIR/data/docs"
rsync -a app.py pyproject.toml uv.lock uv.toml .python-version deploy/sync.sh "$HOST:$DIR/"
rsync -a deploy/gemedit.service "$HOST:.config/systemd/user/"
ssh "$HOST" sh -s <<'EOF'
set -e
cd ~/apps/gemedit
if [ ! -f key.pem ]; then
    # Self-signed, ~100 years: Gemini clients trust it on first use, so keep these files.
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 36500 \
        -subj /CN=gemedit.hjalves.dev -addext subjectAltName=DNS:gemedit.hjalves.dev \
        -keyout key.pem -out cert.pem 2>/dev/null
    chmod 600 key.pem
fi
[ -f editors.env ] || printf '# Comma-separated SHA256 fingerprints (see /whoami). Empty = nobody may edit.\nGEMEDIT_EDITORS=\n' > editors.env
ls data/docs/*.gmi >/dev/null 2>&1 || printf '# Welcome\n\nThis is gemedit, a gemtext editor that works one paragraph at a time.\n' > data/docs/welcome.gmi
./sync.sh
systemctl --user daemon-reload
systemctl --user enable gemedit.service >/dev/null 2>&1
systemctl --user restart gemedit.service
sleep 2
systemctl --user is-active gemedit.service
openssl x509 -in cert.pem -noout -fingerprint -sha256
EOF
