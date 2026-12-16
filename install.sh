#!/usr/bin/env bash
# News Filter installer. Run from inside the unzipped folder:  bash install.sh
set -euo pipefail
DEST="${1:-/mnt/storage/claude/newsfilter}"
SRC="$(cd "$(dirname "$0")" && pwd)"

echo "1/5  Copying files to $DEST"
mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  # keep your own edits to config.env, feeds.json and outlets.json if they already exist
  for f in build.py serve.py install.sh README.md config.env.example; do cp "$SRC/$f" "$DEST/"; done
  for f in feeds.json outlets.json; do [ -e "$DEST/$f" ] || cp "$SRC/$f" "$DEST/"; done
  mkdir -p "$DEST/site" "$DEST/systemd" "$DEST/tests"
  cp "$SRC"/site/index.html "$SRC"/site/app.js "$SRC"/site/style.css "$DEST/site/"
  cp "$SRC"/systemd/* "$DEST/systemd/"
  cp -r "$SRC"/tests/make_fixtures.py "$DEST/tests/"
fi
[ -e "$DEST/config.env" ] || cp "$DEST/config.env.example" "$DEST/config.env"

echo "2/5  Making a private Python environment and installing the Claude library"
python3 -m venv "$DEST/.venv"
"$DEST/.venv/bin/pip" install --quiet --upgrade pip anthropic

echo "3/5  Downloading the news for the first time (about a minute)"
"$DEST/.venv/bin/python" "$DEST/build.py" || echo "   (some feeds failed; see 'Feed health' at the bottom of the page)"

echo "4/5  Setting up the 3x-a-day refresh and the always-on web page"
UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DIR"
for u in newsfilter-build.service newsfilter-build.timer newsfilter-web.service; do
  sed "s#__DIR__#$DEST#g" "$DEST/systemd/$u" > "$UNIT_DIR/$u"
done
systemctl --user daemon-reload
systemctl --user enable --now newsfilter-build.timer newsfilter-web.service
# keep running after you log out / after a reboot
loginctl enable-linger "$USER" 2>/dev/null || echo "   (couldn't turn on linger; the page runs only while you're logged in)"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "5/5  Done!"
echo
echo "   On this PC:     http://localhost:8787"
echo "   On your phone:  http://${IP:-<this PC's IP>}:8787   (same Wi-Fi)"
echo "   Next refreshes: $(systemctl --user list-timers newsfilter-build.timer --no-legend | awk '{print $1, $2, $3}')"
echo
echo "   Optional: for the 'Check this' button run   ant auth login   (or add ANTHROPIC_API_KEY to $DEST/config.env)"
echo "             then: systemctl --user restart newsfilter-web"
