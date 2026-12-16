# News Filter

A personal news page that shows only stories confirmed by several reliable outlets,
flags conflicting reports and fact-checked claims, and shows what state media is pushing.
Refreshes at 6 AM, 1 PM and 9 PM Alaska time.

## Online version (main way to use it)

GitHub refreshes the page at 6 AM, 1 PM and 9 PM Alaska time and publishes it at
**https://thenunder.github.io/newsfilter/**

- Refresh right now: Actions tab -> "Refresh news" -> "Run workflow".
- Free fact-check lookups: add a repository secret named `GOOGLE_FACTCHECK_KEY` (Settings -> Secrets and variables -> Actions).
- Note: GitHub pauses scheduled runs if the repo has no activity for 60 days. If the news stops updating, open Actions and press "Enable workflow".

## Install on your own PC instead (optional)

1. Unzip `newsfilter.zip` anywhere.
2. Open a terminal in that folder.
3. Run: `bash install.sh`
4. Open **http://localhost:8787** on the PC, or **http://PC-IP:8787** on your phone (same Wi-Fi).
   The installer prints the exact address.

It installs into `/mnt/storage/claude/newsfilter`.

## Optional extras

| Extra | Cost | How |
|---|---|---|
| Find existing fact-checks automatically | Free | Put a Google Fact Check API key in `config.env` |
| "Check this" button (AI checks the web for you) | A few cents per check | Run `ant auth login`, or put `ANTHROPIC_API_KEY` in `config.env` |

After changing `config.env`: `systemctl --user restart newsfilter-web`

## Handy commands

| Do this | Command |
|---|---|
| Refresh the news right now | `systemctl --user start newsfilter-build` |
| See when the next refresh is | `systemctl --user list-timers newsfilter-build.timer` |
| See errors from the last refresh | `journalctl --user -u newsfilter-build -n 50` |
| Stop the web page | `systemctl --user stop newsfilter-web` |

## Files you can edit

- `feeds.json`: which sites are read for each topic, how old a story can be, and how many reliable outlets make it "Confirmed".
- `outlets.json`: each outlet's lean (left/center/right) and reliability. Starter values, change them freely.
- `config.env`: keys and limits.

## Testing without internet

`python3 tests/make_fixtures.py && python3 build.py --offline` builds the page from fake sample stories.
