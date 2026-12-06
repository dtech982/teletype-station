# Teletype Station

Interactive menu software and maintenance diagnostics for antique 5-level
Baudot Teletype machines (Model 14, 15, 28 class, 60 WPM, 45.45 baud).

A visitor picks an option on the Teletype keyboard and the machine prints the
result: a short introduction to the machine, wire news, a weather report, a telegram they compose, their photo
as character art, a game
(hangman, or the machine guessing a number they think of), their name as a
block-letter banner to tear off and keep, or their name in Baudot code with an
explanation of how the machine sends it. Everything
runs in an on-screen simulator, so the software can be developed and
demonstrated before a machine is connected.

```
------------------------------------------------------------------------
TELETYPE STATION
FRI DEC 4 2026 1:41 AM
------------------------------------------------------------------------

  A  ABOUT THIS MACHINE
  N  NEWS AND WEATHER
  T  SEND A TELEGRAM
  P  PRINT SOMETHING TO TAKE HOME
  G  GAMES
TYPE A LETTER, THEN CAR RET.
SELECTION: G

GAMES
  H  HANGMAN
  G  THE MACHINE GUESSES YOUR NUMBER
TYPE A LETTER, OR JUST CAR RET. FOR THE MAIN MENU.
SELECTION:
```

Related programs share a submenu so the main menu prints quickly. The
grouping is set by `station.menu` in the config.

## Install

On a Mac, Linux or Raspberry Pi, open Terminal and paste:

```
curl -LsSf https://teletype-station.vercel.app/install.sh | sh
```

On Windows, open PowerShell and paste:

```
powershell -ExecutionPolicy ByPass -c "irm https://teletype-station.vercel.app/install.ps1 | iex"
```

The installer:
- installs uv, which brings its own Python, so no admin rights are needed
- installs the station
- creates the `TeletypeStation` folder in your home folder for settings,
  logs and saved news
- offers to start `ttystation setup`

To update later, see [Versions and updates](#versions-and-updates). Running the
same install line again also updates.

## Versions and updates

Every release has a version number, such as 0.2.0. The station shows it:
- on the banner it prints when it starts
- when VERSION is typed at the main menu
- with `ttystation --version`
- in `ttystation doctor`, which also says when a newer one is out

**Updating from the Teletype.** Type UPDATE at the main menu, then CAR RET.
The station:

1. checks GitHub for a newer version
2. asks before installing it (type YES)
3. prints the installer's progress on the paper
4. starts the new version once, to check that it works
5. restarts into it, so the new banner shows the new number

If the new version will not start, the station puts the old one back. While
files are being replaced, BREAK is ignored, so an update is never left half done.

UPDATE, VERSION, DOCTOR and LONGPHOTO (see [Print your photo](#print-your-photo))
are operator commands: they are not on the menu. To keep visitors out, set an
operator code; UPDATE and LONGPHOTO then ask for it first (VERSION and DOCTOR
only read, so they never ask):

```toml
[station]
operator_code = "TTY1"
```

**Updating from the computer.**

```
ttystation update          # asks first; add --yes to skip the question
```

If the station runs as a service, it is restarted to use the new version.

**How it installs.** A station set up with the one-line installer updates
with uv. A developer's git clone runs `git pull --ff-only`. Anything else uses
pip.

On Windows, a running station may hold its own files open. If an update from
the Teletype fails there, run `ttystation service uninstall`, then
`ttystation update`, then `ttystation service install`.

**For developers.** The version lives only in `ttystation/__init__.py`. Raise
it with every change pushed to main: stations compare it with GitHub's copy,
so an unchanged number means no update is offered. Tag each release `vX.Y.Z`
on GitHub. A failed update falls back to that tag.

## Quick start for developers (simulator)

Requires Python 3.11 or newer. Works on Windows, macOS and Linux.

```
git clone https://github.com/dtech982/teletype-station.git
cd teletype-station
python -m venv .venv
.venv\Scripts\activate          # Windows
source .venv/bin/activate       # macOS / Linux
pip install -e .

ttystation --sim                # real speed, about 6 characters per second
ttystation --sim --fast         # instant output for development
```

Press Ctrl+C to stop. The simulator sends every character through the same
Baudot encoder the real machine uses and decodes it for the screen, so the
screen shows exactly what the machine would print, including characters that
were replaced or dropped.

## News and weather

Both need the internet. They are downloaded when a visitor asks, with a firm
limit (`news.timeout`, `weather.timeout`, 10 seconds). The limit includes
looking up the site's address, so a bad connection cannot stall the machine.

News comes from RSS or Atom feeds. Visitors choose one of four wires:
world news (BBC), United States news (NPR), science and nature (BBC), and
history and culture (Smithsonian). These sources were chosen because they
report carefully and update often, and because their topics rarely overlap. The machine prints the
latest 6 stories in full, one after another, like a wire printer; left alone
it makes a good display. It first prints PRESS BREAK TO STOP THE NEWS AND
RETURN TO THE MENU: BREAK interrupts the broadcast, as it interrupted a sending
station (see [The keys](#the-keys)).

If BREAK cannot be detected on your setup (the calibration's BREAK step finds
out), the news says PRESS CAR RET instead, and CAR RET stops it; other keys are
ignored. On a single-loop machine the computer also hears its own output, so
that echo is ignored and only a real CAR RET stops it. Pressed while a
character prints, CAR RET can reach the computer garbled; that is recognized
too, but if the first press is missed, press it again. In the simulator, press
RETURN.

Every download is saved in `cache/`. If the wire is down, the visitor gets the
last news received, dated with the time it arrived, as long as it is less than
`news.saved_hours` (24) old. Weather is not saved, because an old forecast
would be misleading.

`ttystation/config.example.toml` lists other tested feeds that can be swapped in, such
as NASA or PBS NewsHour.

## Idle mode: on the wire

When no one has used the machine for 10 minutes, the station "goes on the
wire" and prints by itself, the way a newsroom's wire printer did:

- **New stories as they are published.** The wires are read every 5 minutes.
  Only stories that appear after the station started are printed, never a dump
  of old news, and at most 4 an hour, to spare the paper.
- **Bulletins.** On the real news wires, the bell told editors how big a story
  was: 3 rings for URGENT, 5 for BULLETIN, 10 for FLASH. A feed does not say
  how important a story is, so a story counts as big when two different wires
  carry it at once, or its headline says BREAKING. It prints under `BULLETIN`
  with 5 rings, and always, whatever the hourly limit.
- **A time check on the hour.**
- **A daily line test** at 9:00, the check operators ran from a test tape:
  a line of RYRYRY, which works every part of the mechanism, THE QUICK BROWN
  FOX JUMPED OVER THE LAZY DOG'S BACK 1234567890, which uses every letter and
  figure, and `DE` (telegraph for "from") with the station's identity.

Nothing prints overnight (`quiet_hours`, 10 PM to 7 AM), and stories held back
then are dropped, so the morning does not start with a night's backlog.

The first time it prints, the paper says THE STATION IS ON THE WIRE. PRESS CAR
RET FOR THE MENU. A visitor can type a menu letter at any time. BREAK stops
whatever is printing and brings the menu; where BREAK cannot be detected, CAR
RET does.

Settings are in `[idle]` in `config.toml`: when it starts, which wires it
follows, the hourly limit, bulletins, the time check, the line test time and
the quiet hours. `enabled = false` turns it off. The bulletin bell count is
`bell.bulletin`.

## The bell

The bell rings only when a visitor should look up. Short printouts such as the
menu never ring.

| When | Rings |
|---|---|
| A game is won | 1 |
| A visitor's photo arrives | 1 |
| A photo, banner or name in code is ready to tear off | 2 |
| The visitor must act, e.g. the photo address changed | 1 |
| A long printout (60 s or more, e.g. news, About) ends and the machine waits | 1 |

A bell that has already rung counts, so a finished photo doesn't ring again
at the menu. Turn the bell off with `[bell] enabled = false`, or set one
event's count to 0.

## The keys

Every key does the job it did when these machines were in service, so the
station feels right to first-timers and to people who once ran one:

| Key | What it does at the station |
|---|---|
| **CAR RET** | Returns the carriage and ends the typed line, as on Teletypes connected to computers; the station adds the line feed. CAR RET alone at a submenu goes back to the main menu. |
| **LINE FEED** | Only feeds the paper. It never ends or changes an answer. |
| **BREAK** | Interrupts, as it interrupted a sending station: stops any printout, or abandons the question being asked, and the station goes back to its menu. Needs `device.stop_on_break = true`, which the calibration's BREAK step sets when it sees the key. On some models BREAK locks the keyboard: press BRK RLS to type again. |
| **WRU** (FIGS+D, ITA2 machines) | "Who are you?": the station replies with its answer-back, like an answer-back drum, then asks its question again. Set it with `station.answerback` (up to 20 characters; the station name if empty). US machines print $ on FIGS+D and have no WRU. |
| **BELL** | Rings the bell on the machine itself; the station ignores it. |
| **LTRS, FIGS** | Shift between letters and figures, as always. |

## Stopping a printout

Anything long can be stopped, and the station keeps running:

- **Ctrl+C on the laptop** while something prints (or a program waits) stops
  it within about a second, prints `--- PRINTING STOPPED ---` on a fresh line
  in letters shift, and returns to the menu. Ctrl+C at the menu quits.
- **Stop printing** on the photo page stops that visitor's own photo.
- **BREAK key** on the Teletype, if `device.stop_on_break = true`. Off by
  default; the calibration's BREAK step turns it on once it sees the key work
  with your converter.

Every stop is logged in `logs/station.log`; a stopped diagnostic run is
recorded as `STOPPED` in the maintenance log.

A software stop only stops sending characters. The motor keeps running and a
mechanical or electrical fault is not helped by it: keep a physical switch for
the motor and loop supply within the operator's reach.

## Print your photo

```
pip install -e ".[web]"
ttystation --sim                 # prints: [web] photo page: http://localhost:8080
ttystation --sim --web-port 8081 # another port
ttystation --no-web              # without the photo page
```

A visitor presses P. The Teletype prints the page address and a 4-character
code, then waits up to 10 minutes. On the page (open it in a browser on the
laptop) they choose a photo, pick Small, Medium or Large (each shows its print
time), enter the code and press Send to Teletype. The photo is converted to
characters in the browser; only that text reaches the station, and nothing is
stored. The server refuses unknown or expired codes, art wider than the
platen, more than 80 lines or 10 minutes of printing, and any character the
machine cannot print. Those limits are `photo.max_lines` and
`photo.max_minutes`; once a code is entered, the page shows the sizes that code
allows.

**Long prints (operator).** For a bigger picture, the operator types LONGPHOTO
at the main menu (with the operator code, if one is set). The Teletype prints
`LONG PRINT: THIS CODE ALLOWS UP TO 30 MINUTES.` and a code as usual. That one
code allows prints up to `photo.long_minutes` and `photo.long_lines` tall
(30 minutes and 240 lines by default); the next visitor gets the normal limits
again. On the phone, the page says the code allows a long print and offers the
larger sizes. BREAK and the page's Stop button still stop it.

**30 minutes is the most, always.** An antique machine printing much longer
runs hot and wears, so no setting, override or relay accepts a print over 30
minutes or over 400 lines.

The page is a standalone version of the ARTyping generator
(`ttystation/web/`, no build step). Its Typewriter mode still makes templates
for typing by hand. Settings are in the `[photo]` and `[web]` sections of the
config. The server listens on this computer only (`web.host`) unless a relay is set
up, when it also serves the Wi-Fi as the fallback (see below).

## Photos from phones (relay)

Phones can send photos from anywhere through the hosted site, using any
network including mobile data. The station only makes outgoing requests:
nothing on the internet connects to the laptop.

```
phone ──picture as text──▶ teletype-station.vercel.app ◀──"any job for K7HX?"── station ──▶ Teletype
```

When a visitor presses P the station checks the relay (at most 3 seconds):

- **Internet good:** prints `TELETYPE-STATION.VERCEL.APP` and a code.
- **No or slow internet:** prints the laptop's own page on the Wi-Fi
  (e.g. `192.168.1.20:8080`), with `photo.wifi_name` if set.
- **Connection lost while waiting:** after 15 seconds it prints the Wi-Fi
  address and a new code instead.

The relay is in `api/` (Vercel Functions, Python standard library) and
`ttystation/relay_server.py`. It stores only codes and the art text, in
Upstash Redis; records expire by themselves and the text is dropped once
printed. Visitors get 10 wrong codes per 10 minutes.

Setup, once:

1. In Vercel: Storage, add **Upstash for Redis** (free plan) and connect it to
   the project.
2. Settings, Environment Variables: add `STATION_TOKEN` with a long random
   value, e.g. from `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
3. Put the same value in `config.toml` as `[relay] token`. Redeploy.

The station shows `[relay] https://...: reachable` when it starts.

To try the relay without Vercel:

```
python -m ttystation.relay_server --port 3000 --token TEST
# config.toml: [relay] url = "http://localhost:3000", token = "TEST"
```

## Connecting a Teletype

```
ttystation setup
```

Setup walks through everything in plain language, one step at a time:

1. Checks the software is complete.
2. Shows the safety checklist.
3. Finds the interface's port. You unplug it and plug it back in, and the port
   that appears is the one.
4. Asks for the station name, the town for the weather, the Wi-Fi name and the
   relay token (all optional).
5. Writes `config.toml`. Comments in an existing file are kept, and the
   previous version is saved as `config.toml.bak`.
6. Runs calibration (below).
7. Prints a test line with the saved settings.
8. Runs doctor, prints a STATION READY sheet, and offers to start.

If setup is interrupted (Ctrl+C), run it again to continue where it stopped.
Without a machine, it sets up the simulator instead.

To set up by hand instead: run `ttystation ports`, copy `ttystation/config.example.toml`
to `config.toml`, set `mode = "serial"` and `port`, then run
`ttystation calibrate`, the diagnostics, and `ttystation`.

## Running unattended

```
ttystation service install     # start automatically from now on
ttystation service status
ttystation service restart     # e.g. after an update from the computer
ttystation service uninstall
```

Once installed, the station starts by itself and keeps running without anyone
at the computer.

**If it stops:** it restarts by itself. This includes a pulled-out USB cable:
the station tries again after 5, 10, 20, 40 and then every 60 seconds, and
carries on once the cable is back.

**Sleep:** the computer stays awake while the station runs.

**When it starts:**

| System | Starts |
|---|---|
| macOS | at login |
| Linux, Raspberry Pi | at boot |
| Windows | at login |

On macOS and Windows, set the computer to log in automatically for a kiosk.
On Linux, the installer says if one `sudo` command is needed to start before
login.

**Log:** messages go to `logs/service.log` in the station folder.

**Updates:** after UPDATE on the Teletype, the service starts the new version
straight away, without the usual pause.

**What it needs:** the service drives the real machine, so run setup with the
Teletype connected first. The simulator needs a terminal window to show on,
so the service is not available for it.

## Checking everything: doctor

```
ttystation doctor             # everything
ttystation doctor --offline   # skip the internet checks
```

It checks, in plain language, with the fix for anything wrong:
- **Software:** the Python version and the required packages.
- **Settings:** misspelled or invalid settings.
- **Machine:** whether the port is present and free, and whether it is
  calibrated.
- **This computer:** writable folders, and whether the photo page's port is
  free.
- **Internet:** the news wires, the weather service, the photo relay, and
  whether a newer version is out.

Run it first when something is wrong.

**From the Teletype.** Type DOCTOR at the main menu, then CAR RET. The same
checks run, and the result is printed on the paper. To keep it short, only what
needs attention is printed, each with its fix; the checks that passed are
counted:

```
STATION CHECK: SOFTWARE, SETTINGS, TELETYPE, THIS COMPUTER, INTERNET..
WORTH A LOOK: WEATHER SERVICE DOES NOT ANSWER.
  TO FIX: CHECK THE INTERNET CONNECTION.
11 CHECKS PASSED.
WORKING, WITH 1 THING(S) WORTH A LOOK.
```

The dots mean it is waiting on the internet, which can take up to half a
minute. BREAK stops it. The bell rings if something needs a look. Because the
station is running, the Teletype counts as connected and the photo page is
checked as running, rather than tested for being free. Fixes such as "RUN:
TTYSTATION SETUP" are done at the computer.

Settings are also checked every time the station starts. A misspelled setting
gets a warning with a suggestion (`printer.widht: not a known setting... Did
you mean printer.width?`). A value of the wrong kind, such as `width = "wide"`,
stops the station with a message naming the setting.

`config.toml` and `calibration.toml` are ignored by git, so each laptop keeps
its own port and machine settings.

## Calibration

Run this when connecting a machine for the first time, after connecting a
different one, or after adjustments. Patterns print on the Teletype and the
questions appear on the laptop.

```
ttystation calibrate                        # every step
ttystation calibrate --steps width,crfill   # only some; earlier results are kept
ttystation calibrate --list
```

It starts with a safety checklist. The loop current and the selector magnet
wiring must match, and the software cannot check that. Ctrl+C stops at any
time.

| Step | What happens | Sets |
|---|---|---|
| model | Asks for the model on the nameplate. The machine cannot report it. Stops for 8-level ASCII models (33, 35 and similar) | `about.model`, `about.year` |
| speed | Prints at 60, 66, 75 and 100 WPM until you say one is clean | `device.baud` |
| unshift | Figures separated by spaces: do they stay figures? | `printer.unshift_on_space` |
| typebox | Prints figures that differ between US and international type boxes | `printer.code` |
| width | Numbered ruler; you enter the last clean column | `printer.width` |
| crfill | Lines with 0 to 3 pause codes after a carriage return; you pick the first clean one | `printer.cr_fill` |
| keyboard | Press A, then FIGS 5, then type a full row of E's. Shows the codes received, and asks whether your typing printed by itself | `device.echo_input` |
| break | Press BREAK; if the computer sees it, BREAK stops printouts | `device.stop_on_break` |
| feed | Numbered lines; you say which is above the tear bar | `feed_lines` for banner, name and photo |

Results are saved to `calibration.toml` next to `config.toml`, and loaded on
top of it:
- Your own settings and comments are never rewritten.
- To undo the calibration, delete the file.
- At the end, the machine prints a short record of the new settings.
- Each step's result is added to `logs/maintenance_log.csv`.

When the station starts on a serial port that has no calibration, or a
different port from the one calibrated, it prints a reminder on the laptop.

## Diagnostics

```
ttystation diag                    # all tests, operator confirms each one
ttystation diag --tests ryry,fox   # selected tests
ttystation diag --auto             # print everything, no questions
ttystation diag --list
```

Patterns print on the Teletype. Questions appear on the laptop, so a machine
that is misprinting can still be tested. Every result is appended to
`logs/maintenance_log.csv` with a timestamp, which gives a running service
record.

| Test | Checks |
|---|---|
| ryry | Alternating bit patterns; standard check for selector range adjustment |
| fox | Every letter and digit |
| letters, figures | Each shift case on its own |
| shift | Letters/figures shift on every character |
| carriage | Full line width and return to the left margin |
| linefeed | Line spacing |
| bell | Signal bell |
| keyboard | Operator types a line; it is compared with the original and differences listed |
| timing | Characters per second through the link |

## Other commands

```
ttystation print "HELLO FROM 1936"
echo "some text" | ttystation print
```

## Configuration

See `ttystation/config.example.toml`, which lists every setting. The settings most likely to need changes:

- `device.protocol`: `"baudot"` sends raw 5-bit codes. Use `"ascii"` if the
  converter accepts ASCII and does the conversion itself.
- `printer.code`: `"us"` or `"ita2"`. Must match the machine's type box.
  Check with the `figures` test.
- `printer.cr_fill`: raise to 2 if the first character of a line smears
  because the carriage has not finished returning.
- `device.echo_input`: leave `false` when the keyboard prints its own
  characters (normal on a single loop). Set `true` if typed text does not
  appear on paper.

## Adding a menu program

1. Create `ttystation/programs/myprogram.py`:

   ```python
   from .base import Program

   class MyProgram(Program):
       key = "Q"
       title = "QUOTE OF THE DAY"

       def run(self, tty):
           tty.paragraph("ANY TEXT. IT IS UPPERCASED, CLEANED AND WRAPPED.")
           answer = tty.read_line("ANOTHER? Y OR N: ")
   ```

2. Add it to `REGISTRY` in `ttystation/programs/__init__.py`.
3. Add its name to `station.programs` in the config, and to `station.menu`
   (on its own, or inside a submenu). Its settings come from a
   `[myprogram]` section.

Keys must differ within one menu; a program inside a submenu may share a
letter with a main menu entry. Use letters for menu keys. Digits on a Teletype keyboard need the FIGS key
first, which visitors will not know to press.

## Layout

```
ttystation/
  baudot.py       Baudot code tables, encoder and decoder
  text.py         Cleaning modern text for the machine
  terminal.py     Teletype class, simulator link, serial link
  config.py       Defaults and config.toml loading
  station.py      Visitor menu loop
  diagnostics.py  Maintenance tests and log
  calibration.py  Measures the machine, writes calibration.toml
  net.py          Downloads with a firm time limit
  wizard.py       ttystation setup
  doctor.py       ttystation doctor
  configcheck.py  Checks settings for misspellings and wrong values
  tomledit.py     Changes config.toml values, keeping comments
  ports.py        Finding and opening the interface's serial port
  service.py      Unattended running: supervisor, and macOS/Linux/Windows services
scripts/          One-line installers (also served at teletype-station.vercel.app)
  jobs.py         Photo pairing codes, job validation
  webserver.py    Photo web page and job API (optional web extra)
  relay_server.py The hosted relay (Vercel Functions in api/ use it)
  relay_client.py Station side of the relay, Wi-Fi fallback
  ratelimit.py    Per-visitor limits, shared by both servers
  web/            The photo page: HTML, CSS, JS
  programs/       About, news, weather, telegram, photo, games, name banner, name in Baudot
tests/            python -m unittest
```

## Hardware notes and open questions

Written for the ttyloopdriver board (60 mA loop, USB powered). Things to
confirm when the machine is connected:

- **Host interface.** The defaults assume the board appears as a USB serial
  port taking 5-bit codes at 45 baud, 1.5 stop bits. If it expects something
  else, only `[device]` settings or `SerialLink` in `terminal.py` should need
  to change.
- **Keyboard input.** Whether the board passes keyboard signals back to the
  computer. Without this, the menu needs another input device.
- **Loop echo.** On a single loop the computer may receive its own output.
  Input is cleared before each prompt to handle this.
- **One-line input.** A Model 15 does not return the carriage at the end of a
  line by itself, so visitor answers are limited to one line.
- **Safety.** The board produces 120 V pulses. Keep loop wiring enclosed and
  out of reach in a public setting.

## Tests

```
pip install -e ".[web,test]"   # web tests are skipped without these
python -m unittest -v
```
