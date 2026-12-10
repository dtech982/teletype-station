# Teletype Station

Interactive menu software and maintenance diagnostics for antique 5-level
Baudot Teletype machines (Model 14, 15, 28 class, 60 WPM, 45.45 baud).

A visitor picks an option on the Teletype keyboard and the machine prints the
result: a short introduction to the machine, wire news, a weather report, a telegram they compose, their photo
as character art, a game
(hangman, the machine guessing a number they think of, tick-tack-toe, a week
on the 1929 stock market, a newspaper front page made from five words
they give, or wartime convoys to escort past U-boats), their name as a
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
  M  SEND A MESSAGE
  P  PRINT SOMETHING TO TAKE HOME
  G  GAMES
TYPE A LETTER, THEN CAR RET.
SELECTION: G

GAMES
  H  HANGMAN
  G  THE MACHINE GUESSES YOUR NUMBER
  O  TICK-TACK-TOE
  S  THE 1929 STOCK MARKET
  F  MAKE THE FRONT PAGE
  U  WOLFPACK: ESCORT THE CONVOY
TYPE A LETTER, OR JUST CAR RET. FOR THE MAIN MENU.
SELECTION:
```

Related programs share a submenu so the main menu prints quickly. The
grouping is set by `station.menu` in the config. SEND A MESSAGE holds SEND A
TELEGRAM (T) and SEND A TELEX (X); a station whose own menu still has the
telegram on the main menu is moved to this, once, at its next start
(recorded as `telex` in `station.programs_added`, so a menu rearranged
afterwards stays as it is).

When an update brings a new program, a station whose `config.toml` lists its
own `programs` and `menu` (as setup writes it) gets it once, at the next
start: it is added to both lists, in the submenu it belongs to (new games in
GAMES), and recorded in `station.programs_added`. Remove it from the lists
afterwards and it stays removed.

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
2. asks before installing it: type YES, then the operator code
3. prints the installer's progress on the paper
4. starts the new version once, to check that it works
5. restarts into it, so the new banner shows the new number

If the new version will not start, the station puts the old one back. While
files are being replaced, BREAK is ignored, so an update is never left half done.

Anyone may type UPDATE to see whether a new version is out, but installing it
puts the station out of use for a minute or two, so it takes the operator code.
With no code set, updates are installed from the computer only.

VERSION, DOCTOR, UPDATE, LONGPHOTO and SETTINGS are not on the menu; they are
typed in full at the main menu. VERSION and DOCTOR only read, and LONGPHOTO
(see [Print your photo](#print-your-photo)) is a secret menu item open to
whoever knows it, since a long print can always be stopped. SETTINGS, and
installing an update, take the operator code. The code can be set only on the
computer, in `config.toml` or with `ttystation setup`, never from the Teletype:

```toml
[station]
operator_code = "TTY1"
```

## Settings at the Teletype

A station with no screen or keyboard, such as a Raspberry Pi behind the
Teletype, can be run from the Teletype alone. Type SETTINGS at the main menu,
then the operator code. SETTINGS stays locked until an operator code is set.

- **The code cannot be read on the paper.** The machine prints its own keys,
  so, as timesharing systems did on Teletypes, the station first prints a
  black patch of overstruck letters (M, W and X), and the code is typed on top
  of it.
- **Three wrong codes** within 10 minutes lock out the code (SETTINGS, and
  installing updates) for 15 minutes, so it cannot be guessed.

```
SETTINGS
  T  TELEX
  S  ALL SETTINGS, SECTION BY SECTION
  P  PROGRAMS AND MENU
  W  WEATHER PLACE
  N  NEWS WIRES
  M  MACHINE: PORT, CALIBRATION, LINE TESTS
  G  LOG: THE LATEST ENTRIES
  U  UPDATE THE SOFTWARE
  C  STATION CHECK
  L  LONG PHOTO PRINT
  R  RESTART THE STATION
```

The Teletype is meant to be the whole terminal for its computer. Every setting
in `config.toml` can be read and changed from SETTINGS, with these exceptions:

- **Installing** (`ttystation setup`, the one-line installer, and
  `ttystation service install`) is done on the computer, which needs a screen
  and keyboard for that anyway. Everything the installer asks can be changed
  later at the Teletype.
- **The operator code** is set on the computer only, so a person at the
  Teletype cannot change it. It is never printed. It shows as SET or NOT SET.
- **The relay token** (the hosted site's owner only) has lowercase letters,
  which a Teletype cannot type. It can be cleared at the Teletype, but it must
  be set on the computer. Other stations need no token.
- **File locations** (log, cache, calibration and directory files) are not
  moved from the Teletype.

What each entry does:

- **TELEX** has every telex setting (see [Telex](#telex-station-to-station)):
  joining the network, who may send, the approved and block lists (with BLOCK
  THE LAST SENDER), listing, quiet hours, the answerback, name and place,
  directory notes and removals, telex on or off, and the station's status at
  the exchange. R reprints received telexes. X leaves the network: this
  station's own number only (see
  [Leaving the network](#leaving-the-network)).
- **ALL SETTINGS** goes through `config.toml` section by section. Each setting
  prints its explanation from `config.example.toml`. A new value is checked
  before it is saved: numbers must be in range, choices must be on the list,
  web addresses must start with `http://` or `https://`, and times must be real times.
  Comments in `config.toml` are kept. Settings that apply at once say so.
  Settings that need a restart offer one.
- **PROGRAMS AND MENU** switches programs on and off and changes the menu
  order and submenus. A menu with two entries on one letter is refused.
- **WEATHER PLACE** looks up a US town and saves its position for the
  forecast.
- **NEWS WIRES** adds wires from a list or by address (each new wire is
  fetched once to check it works), and removes or reorders them. It also
  chooses the wires that idle mode follows.
- **MACHINE** picks the serial port, runs calibration on the paper, and runs
  the line tests. Measured values go to `calibration.toml`.
- **LOG** prints the last 15 lines of the station log. The operator code,
  telex key, relay token and relay station key are replaced with (HIDDEN).
- **RESTART** restarts the station, for example to use settings that need it.

**Machine settings are tried first.** A wrong port, speed or code could leave
the Teletype printing gibberish, with no screen to fix it from. So, as a
computer does with new display settings, the station saves a copy of its
settings, restarts with the change, and asks for OK on the Teletype. If OK is
not typed within 60 seconds, it puts the old settings back by itself and
restarts again.

**Typed and downloaded text is checked.** Answers typed at the Teletype are
limited to 500 characters and never run as commands. Text from outside the
station (news, forecasts, telexes from other stations) has control
characters removed, so it cannot ring the bell or print over a line. The
station works without a shell, `eval` or pickle. The telex exchange limits
failed logins per address, requests per station, and the directory size.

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

The weather first asks whether the visitor wants the station's own town
(set it with WEATHER PLACE in settings): CAR RET or Y prints it, a town's
name prints that town instead, and N asks which town. After each forecast
it asks `ANOTHER TOWN? TYPE ITS NAME, OR CAR RET`, so a visitor can look up
home:

```
WEATHER FOR SAN JOSE, CALIF.? Y, OR ANOTHER TOWN: SPRINGFIELD
  1  SPRINGFIELD, MISSOURI
  2  SPRINGFIELD, ILLINOIS
  3  SPRINGFIELD, MASSACHUSETTS
NUMBER, OR CAR RET: 2
FORECAST FOR SPRINGFIELD, ILLINOIS
```

A state narrows it at once (`PORTLAND, OR`, `PORTLAND MAINE`), and a town
with only one match needs no number; on a keyboard left in LTRS, Q W E R T
count as 1 to 5. Visitors may ask for one town after another; a blank line
or walking away (`weather.idle_timeout`, 2 minutes) ends the page with one
tear line. Towns are found by the free Open-Meteo lookup, and the forecast
is the National Weather Service's, so only US towns work. A visitor's town
gets `other_periods` (2) forecast periods, to save paper, and never changes
the station's town. `ask_other = false` prints the station's town only,
without asking.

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
| The visitor must act, e.g. the photo address changed, a periscope sighted | 1 |
| Something bad in a game, e.g. a torpedo (`alarm`) | 2 |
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

**MENU**, typed as the answer to any question, goes straight back to the
main menu: from a program, a submenu, or anywhere in SETTINGS, however many
screens deep. The banner at start-up says so, and SETTINGS says so on the way
in. (Only the word on its own counts: a telegram that says "MENU" among other
words is just a telegram.)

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

## Tear lines

Everything a visitor takes away ends with the same tear line, so it is plain
where to tear the paper off:

```
- - - - - - - - - - - - - - - TEAR HERE - - - - - - - - - - - - - - - -
```

- **Keepsakes** (photo, name banner, name in Baudot, telegram) have one above
  and one below, so the piece comes away clean.
- **News, weather and telexes** have one at the end, after `- 30 -` or
  `NNNN` (and after a news broadcast that was stopped).
- After the line the paper feeds `[printer] tear_feed` (6) lines, to bring it
  up to the tear bar; a program with its own `feed_lines` uses that instead.
  The calibration's feed step tells you the right number.
- `[printer] tear_lines = false` leaves them all out (telegrams' sheet sizes
  too); `[telegram] sheet` still chooses the telegram's own.

Both are under SETTINGS, ALL SETTINGS, PRINTER. Idle-mode wire stories,
time checks and line tests have none: they run on, like a wire room's roll.

## Hangman

Under GAMES. The visitor guesses a word one letter at a time, or types the
whole word; `[hangman] max_misses` (6) misses lose. Each turn is one line:

```
- - - - - - - -   MISSES: E (5 LEFT)   LETTER: ?
A WORD ABOUT SHIPS. THAT COSTS A MISS.
- - - - - - - -   MISSES: E (4 LEFT)   LETTER:
```

- Online, each game's word comes from
  [Datamuse](https://www.datamuse.com/api/), a free word service that needs
  no key, on a theme (SHIPS, RAILROADS, THE OCEAN...) the visitor is not
  told. `?` buys it as a hint for one miss, and a lost game ends with it.
  `show_theme = true` tells it at the start instead, for an easier game.
- Only common nouns of 5 to 10 letters are kept, and they go through the
  station's word filter (`[telegram] filter`). The last 50 words are not
  picked again, online or not.
- Every theme's words are saved in the cache folder. With the internet down
  or slow (`online_timeout`, 3 seconds), a game uses a saved theme, and with
  none saved, the built-in words. After a failed download the station stays
  off the internet for 10 minutes, so no one waits on a dead connection.
- `themes = ["THE OCEAN", "TRAINS"]` picks your own themes (written to follow
  "A WORD ABOUT"); `online = false` uses only the built-in words.
- `words = ["TELEGRAPH", "PLATEN"]` uses your own list instead, always.

All are under SETTINGS, ALL SETTINGS, HANGMAN.

## Tick-tack-toe

Under GAMES. The visitor is X and the machine O, and they take turns going
first. The squares are letters, so no one needs the FIGS key (figures 1 to 9
work too). The board prints once a round, after both have moved:

```
YOU TAKE E. THE MACHINE TAKES B.

  A : O : C
 ---:---:---
  D : X : F
 ---:---:---
  G : H : I
YOUR SQUARE:
```

- `skill` in `[tictactoe]`: "easy" (many mistakes), "fair" (the default, a
  few, so visitors can win) or "perfect" (never loses; a draw is the best
  anyone can do). The machine never misses a win that is on the board.
- Beat the machine and it asks a name, then prints a certificate of victory
  between tear lines (`certificate = false` for none). The name goes through
  the word filter.
- A blank line gives up; walking away ends the game after `idle_timeout`.

## The 1929 stock market

Under GAMES. The visitor has 1,000 dollars and a week on the market in
October 1929. Each session prints one line of ticker tape and a line of
news, and one key decides: B to buy, S to sell everything, H or CAR RET to
hold.

```
WED OCT 23   GM 72 UP 3   RCA 112 UP 7   X 247 UP 8
AN ECONOMIST SAYS STOCKS ARE AT 'A PERMANENTLY HIGH PLATEAU.'
101 RCA. CASH 0 DOLLARS. OWED 8,999 DOLLARS. B, S OR H:
```

- The broker offers margin at the start, as brokers did: 10 percent down,
  the rest borrowed, so 1,000 dollars buys 10,000 dollars of stock.
- The market mostly climbs Monday to Wednesday (Oct. 21-23), but not
  always: each game has one tip, from a barber or a shoeshine boy, that may
  be right or wrong, and in some games Wednesday ends in a sell-off.
- Black Thursday (Oct. 24) comes twice. At noon, in the panic, the phones
  are jammed and there is only selling: sell now, or wait? At the close the
  bankers have bought and the market has steadied. Then Black Monday and
  Black Tuesday (Oct. 28 and 29): the crash.
- The broker checks margin accounts after every session: when what the
  visitor owns falls under 5 percent of the stock's value, that is a margin
  call. The shares are sold, the game ends, and the visitor may owe more
  than they had. On Black Tuesday every margin account is called.
- The ending prints a statement of account between tear lines: A FORTUNE,
  OUT IN TIME, BROKE EVEN, STILL HOLDING (with what the shares were worth by
  1932), SAFE IN THE MATTRESS, A LOSS or MARGIN CALL.
- GM, RCA and U.S. Steel (X on the tape) led the 1929 market. Prices are
  simplified for the game and differ each time; RCA swings hardest, steel
  least. The 1932 lows are the real ones.

## Wolfpack

Under GAMES. The visitor commands an escort guarding three ships of a
wartime convoy, through U-boats hidden on an 8 by 8 grid (columns A to H,
rows 1 to 8): one three squares long and the others two, never touching,
not even corner to corner. Each turn is one shot:

```
OCT 12 1942. CONVOY HX 212, NEW YORK TO LIVERPOOL AT 9 KNOTS: LIVERPOOL IN
20 TURNS. YOUR ESCORT GUARDS THREE OF ITS SHIPS:
  ARDMORE, STEAM MERCHANT, 5,412 TONS: WHEAT. 47 ABOARD.
  SILAS WHITCOMB, LIBERTY SHIP, 7,176 TONS: STEEL. 62 ABOARD.
  SILVER FERN, MOTOR TANKER, 8,102 TONS: FUEL OIL. 48 ABOARD.
TWO U-BOATS ARE WAITING. WEATHER: GALE. HEAVY SEAS MAKE ASDIC UNRELIABLE.
FIRE AT: D4
D4 MISS. ASDIC CONTACT.
PERISCOPE SIGHTED, ROW 5.
FIRE AT: D5
D5 HIT. U-BOAT DAMAGED.
```

- ASDIC CONTACT (the Royal Navy's sonar): a U-boat is in a square next to
  the shot, corners included. In a gale, heavy seas make ASDIC miss about
  half the contacts, so a plain MISS proves less.
- Each U-boat has a hidden clock. When it runs out, the U-boat torpedoes a
  ship (the bell rings twice, `[bell] alarm`) and dives and slips away to a
  new hiding place: what was learned about it is lost. A turn before, a
  lookout sights its periscope and the bell rings once. A hit puts a U-boat
  off its attack.
- When a ship goes down with men in the water, the machine asks `STOP FOR
  SURVIVORS? Y OR N`. Stopping picks up most of those who would otherwise
  die, but a turn passes without a shot while the U-boats' clocks run on.
  Steaming on costs nothing now, and the record says so: NO ATTEMPT WAS
  MADE TO PICK UP SURVIVORS.
- `M` (or `?`) prints the shots so far: X a hit, O an ASDIC contact, - a
  miss. A blank line gives up.
- Keys are forgiven: on a Teletype keyboard Q W E R T Y U I are the figures
  1 to 8, so BR is read as B4, and a keyboard left in FIGS sends ?4 for B4,
  read as B4 too. Row first (4B) works.

**The convoys.** A session (one visitor, from the first game until they
leave) starts on a random date between August 1941 and December 1944. As
escort groups did, the escort takes each convoy home from where the last
one arrived, a few days later: west from Liverpool with an ON or ONS convoy
(to Halifax, or New York from September 1942), back east with an HX or SC,
now and then north to Russia with a PQ or JW convoy (one more U-boat, and
cold water) and back with a QP or RA, or across with an AT troop convoy.
The series and their numbers follow the real ones for the date. The
convoy's speed sets the turns: a slow SC convoy is 23 turns under attack, a
fast troop convoy 16. Should a session reach May 8 1945, the war ends.

**The ships.** Steam merchants, motor tankers, Liberty ships (from 1942),
Victory ships (from mid-1944) and troopships, with cargo for the route:
food, steel and oil to Britain, tanks and aircraft to Russia, and coal or
nothing at all ("in ballast") going west. Losing a troopship makes any
convoy HEAVY LOSSES. A ship that is sunk is never seen again in the
session; one that arrives may sail again from where it arrived ("IN WITH
HX 212 LAST TIME"). The ship names are made up.

**Continuing.** After each convoy the machine asks `CONTINUE? Y OR N`. Each
convoy is harder than the last: the U-boats' clocks run a turn shorter
every second convoy (four turns at most), and from the seventh convoy a
third U-boat waits. A convoy that loses all three ships ends the session:
THE ADMIRALTY RELIEVES YOU OF COMMAND, and the record prints. Played with
care, that comes after about eight convoys.

**The record.** After each game the result and one line of losses so far
(`SO FAR: 2 SHIPS LOST, 57 LIVES. 3 U-BOATS SUNK, 132 LIVES.`). When the
visitor answers N to CONTINUE, a convoy is lost, or the war ends, the
record prints once,
between tear lines, to take home: a signal to the Admiralty for each
convoy, then the ships lost the way the official loss lists (*British
Vessels Lost at Sea 1939-45*) wrote them, then the U-boats sunk, a line
each. A visitor who simply walks away gets none: no record is typed to an
empty room, nor to a session where no convoy got in and nothing was lost.

```
RECORD OF THE ESCORT
OCT 12 1942 TO NOV 9 1942, 2 CONVOYS

SIGNALS TO ADMIRALTY
OCT 26 1942  CONVOY HX 212 ARRIVED LIVERPOOL, 2 OF 3 SHIPS. U-BOATS SUNK
             1 OF 2, 14 SHOTS. CONVOY ARRIVES. WELL DONE.
NOV  9 1942  CONVOY ON 144 ARRIVED NEW YORK, 3 OF 3 SHIPS. U-BOATS SUNK
             1 OF 2, 11 SHOTS. CONVOY INTACT. COMMENDATION.

SHIPS LOST THIS SESSION
OCT 14 1942  STEAM MERCHANT ARDMORE (5,412T), CONVOY HX 212, SUNK BY
             U-BOAT, NORTH ATLANTIC. CARGO WHEAT. COMPLEMENT 47 (31 DEAD
             AND 16 SURVIVORS). NO ATTEMPT WAS MADE TO PICK UP
             SURVIVORS.

U-BOATS SUNK THIS SESSION
OCT 23 1942  U-BOAT, TYPE VIIC, CONVOY HX 212. 42 DEAD, 6 SURVIVORS.
NOV  4 1942  U-BOAT, TYPE IXC, CONVOY ON 144. 52 DEAD, ALL HANDS.

THIS SESSION: 1 SHIP LOST, 31 LIVES. 2 U-BOATS SUNK, 94 LIVES.
THEY HAVE NO GRAVE BUT THE SEA.

WED DEC 9 2026 11:53 PM  TELETYPE STATION
```

Crews and losses are randomized in realistic ranges for each type (a
Liberty ship about 60 with her Navy gunners, a troopship thousands;
tankers burned, and Arctic water killed in minutes). The merchant ships get
the full entry; U-boats are recorded by type, not by number: every number
was a real boat with a real crew. The last line echoes the Tower Hill
Memorial in London, to merchant seamen lost at sea. `report = false` leaves
the signals out of the record; `roll = false` leaves out the losses and the
running line.

**Balance.** `u_boats` is 1 (easier), 2 (the default) or 3 (a whole
wolfpack). The clocks were tuned by playing thousands of games with a bot
that shoots like a visitor: with two U-boats, about four first convoys in
five end with two or three ships saved. `turns` sets the turns to port for every
convoy (0, the default: by its speed).

## Make the front page

Headline mad libs, under GAMES. The machine asks for five words: a person's
name, a city or town, an animal, a thing, and a verb ending in ED. CAR RET
alone and "the editor" picks one. Then it types tomorrow's front page between
tear lines:

```
                      THE TELETYPE STATION GAZETTE
------------------------------------------------------------------------
VOL. 1  NO. 340      SAN JOSE, CALIF., SUN. DEC. 6, 2026      FIVE CENTS
------------------------------------------------------------------------

                               E X T R A

 G I R A F F E   J U G G L E D   F I R S T   N A T I O N A L   B A N K
         BOLD DAYLIGHT CAPER IN PARIS: GETAWAY ON AN ACCORDION

PARIS, DEC. 6 (TELETYPE) -- POLICE ARE SEEKING A GIRAFFE WHO JUGGLED THE
FIRST NATIONAL BANK AT NOON AND FLED WITH 99 DOLLARS. ADA, A TELLER,
CALLED IT 'VERY POLITE ABOUT THE WHOLE THING.'

                         (CONTINUED ON PAGE 8)

IN OTHER NEWS
  ACCORDION PRICES DOUBLE IN PARIS
  ADA DENIES ALL KNOWLEDGE OF GIRAFFE
  PARIS ZOO GETS SECOND GIRAFFE
------------------------------------------------------------------------
```

- About 45 stories are built in, one picked at random each time, and 40
  IN OTHER NEWS headlines (briefs), three of them on each page. `briefs`
  sets how many (0 to 6; 0 for none).
- The words go through the station's word filter (`[telegram] filter`); a
  word it stops is asked for again.
- `[headline] paper` names the newspaper (empty: THE station name GAZETTE).
- Add your own briefs with `brief_headlines = ["{NAME} OPENS {THING} MUSEUM"]`
  (or at the Teletype, SETTINGS, ALL SETTINGS, HEADLINE), and your own
  stories in `config.toml`; `only_mine = true` prints only yours:

  ```toml
  [[headline.stories]]
  headline = "{ANIMAL} OPENS BAKERY IN {PLACE}"
  deck = "LINE AROUND THE BLOCK: {NAME} BUYS FIRST LOAF"
  story = "{PLACE}, {DATE} (TELETYPE) -- THE NEW BAKERY SOLD {NUMBER} PIES BY NOON."
  ```

  The blanks are `{NAME}`, `{PLACE}`, `{ANIMAL}`, `{THING}`, `{ACTION}` (the
  verb in ED), `{A_THING}` and `{A_ANIMAL}` (with A or AN), `{NUMBER}` (picked
  by the machine), `{STATION}` and `{DATE}` (DEC. 6). Keep a headline under
  about 35 characters, so it prints letter-spaced across the page.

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

**Long prints (a secret menu item).** For a bigger picture, type LONGPHOTO at
the main menu. It is not listed on the menu and needs no code; anyone who
knows it can use it, and BREAK (or CAR RET) stops a print. The Teletype prints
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

**Any station can use it, with nothing to set up.** The first time, a
station signs up with the relay by itself. It makes its own secret key, and
the relay gives it a station id. Both are saved in `config.toml` as
`[relay] station_id` and `station_key`, like the telex key; a station with no
settings file keeps them in its cache folder instead. Nobody hands out a
token, and no station learns anything about another:

- **A code belongs to the station that made it.** No other station can collect
  its picture, report on it or take it over.
- **The relay keeps only a fingerprint of each key.**
- **Limits keep the free plan safe:** 5 sign-ups per address a day, 120 codes
  per station an hour, and a cap on requests per station. Phones keep their
  own limits.
- **A station unused for 400 days is forgotten.** If it comes back, it signs
  up again by itself.

### Running the hosted site (its owner only)

Setup, once:

1. In Vercel: Storage, add **Upstash for Redis** (free plan) and connect it to
   the project. Redeploy.
2. Optional, in Settings, Environment Variables:
   - `STATION_TOKEN`: a long random value, e.g. from
     `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Put the
     same value in your own station's `config.toml` as `[relay] token`. Your
     station then skips the per-station limits. Never give it to anyone else.
   - `EXCHANGE_OWNER_TOKEN`: a different long random value. It lets you
     remove telex stations and turn photo stations away. Keep it in a password
     manager, not in `config.toml`.
   - `RELAY_OPEN` = `0` stops new stations from signing up. Stations that
     already have an id keep working.

**Turning a station away.** The Vercel Functions log shows each new
station's id and every code it registers (`relay: station 3f9a1c0b7e2d
registered code K7HX`). To stop one station:

```
ttystation relay ban 3f9a1c0b7e2d        # asks for EXCHANGE_OWNER_TOKEN, without showing it
```

The station shows `[relay] https://...: reachable` when it starts.

To try the relay without Vercel:

```
python -m ttystation.relay_server --port 3000 --owner-token OWNERTEST
# config.toml: [relay] url = "http://localhost:3000"   (it signs up by itself)
```

## Telegrams

SEND A TELEGRAM asks for TO, MESSAGE and FROM, turns each period into STOP,
and types the telegram. There is no printed telegram paper at the station,
so the machine types the blank too: a box across the full width of the paper
holds what a real blank had printed on it, and the message is typed plain
below it, as the receiving machine typed it on a real blank:

```
.----------------------------------------------------------------------.
: .----------------.                                .----------------. :
: :CLASS OF SERVICE:        T E L E G R A M         :    SYMBOLS     : :
: :THIS IS A FAST  :                                :DL  DAY LETTER  : :
: :MESSAGE UNLESS  :        TELETYPE STATION        :NL  NIGHT LETTER: :
: :ITS CLASS IS    :                                :LT  LETTER      : :
: :SHOWN ABOVE.    :        SAN JOSE, CALIF.        :    TELEGRAM    : :
: '----------------'                                '----------------' :
'----------------------------------------------------------------------'
THE FILING TIME SHOWN IN THE DATE LINE IS LOCAL TIME AT POINT OF ORIGIN.

1205P PST DEC 06 26 TS001
TS001 CK 8 PD TELETYPE STATION 910 3561
NL MARGARET SMITH
HAPPY BIRTHDAY STOP SEE YOU SATURDAY STOP DIMA

(8).
```

- The date line has the time filed, the date and the station's own message
  number (its initials and a count that goes on after a restart). The next
  line has the word count (CK), PD for paid, the station and, once it is on
  the telex network, its telex number. The count is repeated at the end.
- The heading uses only characters every Teletype prints, and follows the
  paper width (`[printer] width`). Each boxed line is a full line of the
  platen, so the heading takes about 2 minutes at 60 WPM; that is why only the
  heading is boxed. On paper narrower than 56 columns, or with
  `style = "plain"`, the station types the quicker plain telegram instead.
- `service` puts a class before the name: DL day letter, NL night letter, LT
  letter telegram, or nothing for full rate.
- A message longer than `max_words` (50) is refused and asked for again; an
  empty one cancels the telegram.
- **Tear lines** mark a sheet the size of a real telegram: half a sheet
  (33 lines, 5 1/2 inches at 6 lines an inch) when the telegram fits on one,
  which any telegram within the 50-word limit does, or a full sheet (66 lines)
  for a longer one. The paper then feeds `feed_lines` (6) more, to bring the
  bottom tear line up to the tear bar (see [Tear lines](#tear-lines)). `sheet`
  chooses "auto", "half", "full", or "off" for no tear lines; `sheet_lines` is a full sheet's lines, for
  paper or spacing that differ.

The settings are in `[telegram]`, and at the Teletype under SETTINGS, then
ALL SETTINGS, then TELEGRAM.

### Telegrams from the web

Anyone can send a telegram to a station from a phone or computer, by its
telex number, at **teletype-station.vercel.app/telegram**. A link like
`/telegram?to=9104271` fills the number in, for a sign or QR code beside the
machine. The page shows the station's name, counts the words (up to 50) and
shows the telegram exactly as the Teletype will type it. The station types
it on its blank when the machine is free, never in the middle of something
else, and the sender's receipt (e.g. `K7Q4-MX2P`) shows when it printed.

A station takes web telegrams only once it is on the telex network. Who may
send them is the station's choice (`web` in `[telegram]`, or SETTINGS, TELEX,
G, then O):

- **`code`** (the default): only with a code the Teletype prints. SEND A
  TELEGRAM says how to send one from a phone, and that this machine takes
  them only with a code; typing C prints one, in the same style as the photo
  printer:

  ```
  ON YOUR PHONE, GO TO
      TELETYPE-STATION.VERCEL.APP/TELEGRAM
  ENTER TELEX NUMBER 910 3561 AND THIS CODE:

      CODE  K 7 H X

  THE CODE IS GOOD FOR ONE TELEGRAM, FOR 30 MINUTES. IT PRINTS HERE WHEN THE
  MACHINE IS FREE.
  ```

  The page then asks for the code. Wrong codes are limited to 10 an hour from
  one address, so they cannot be guessed.
- **`open`**: from anyone with the station's telex number. SEND A TELEGRAM
  says so, under the address and number.
- **`off`**: none, and SEND A TELEGRAM says nothing about phones.

Every station also decides:

- **Word filter** (`filter`, on by default) keeps profanity off the paper:
  of web telegrams and of telexes. It sees through the usual disguises:
  figures and signs for letters (`0` for O, `1` or `!` for I, `@` for A, `$`
  for S, ...), stretched letters (`FUUUCK`), letters spaced or dotted apart
  (`F U C K`, `F.U.C.K`), starred letters (`F*CK`) and PH for F. It matches
  whole words, so CLASS, ASSIST and SCUNTHORPE print as they should. The
  exchange checks too, so the sender is asked at once to reword. Add words of
  your own with `filter_words` (or W on the same screen). No filter catches
  everything a determined person can invent; that is what HOLD is for.
- **Hold** (`hold`) keeps web telegrams until the operator has read them: a
  short note prints ("A TELEGRAM FROM THE WEB IS WAITING"), and SETTINGS,
  TELEX, G, then A lists them, to print or decline. On the computer,
  `ttystation telex held` shows them and `ttystation telex decline N`
  declines one. The sender's receipt says whether it was printed or declined.
- **Limits**: 5 telegrams an hour from one address, 30 an hour to one
  station. Quiet hours hold them like telexes.

Held telegrams are kept in `telegram-held.json` in the cache folder, readable
only by the computer's user, for up to 30 days. The exchange keeps the
receipt for 30 days, with the telegram as it was typed, so the receipt link
shows it again; only someone with the receipt can see it.

### Delivery codes: a telegram to read on a phone

A telegram typed at the station can go online too, so whoever it is for can
read it on a phone, pass it on, and answer it. After FROM, SEND A TELEGRAM
asks `SHARE IT ONLINE TOO, TO READ ON A PHONE? TYPE YES OR NO`. On YES, a
delivery slip is typed under the telegram, above the bottom tear line:

```
----------------------------------------
TO READ THIS TELEGRAM ON A PHONE, SHARE IT, OR ANSWER IT: GO TO
TELETYPE-STATION.VERCEL.APP/T
DELIVERY CODE  K7Q4-MX2P
```

- **teletype-station.vercel.app/t** asks for the code (or `/t?code=K7Q4MX2P`
  opens it at once) and shows the telegram exactly as it was typed, in
  Courier, with a button to share the link.
- **One reply** can be sent from that page. It prints at the station the
  telegram came from, on the blank, routed `PD WEB REPLY TO TS001`, and goes
  through the same word filter, limits and HOLD as any web telegram. The
  delivery code stands in for a printed code, so a reply arrives even when
  the station takes web telegrams only with a code; with `web = "off"` no
  replies are taken.
- The word filter runs first: a telegram it stops still prints, but is not
  shared. If the exchange cannot be reached, the telegram prints without a
  slip.
- Only stations on the telex network can share. `share = false` in
  `[telegram]` (or SETTINGS, ALL SETTINGS, TELEGRAM) stops the question.

A shared telegram is kept at the exchange for 30 days, listed nowhere, and
readable only with its code; unknown codes are limited to 30 an hour from one
address, so they cannot be guessed.

## Telex: station to station

Teletype stations can send each other telexes, as machines did on the Telex
and TWX networks. Real Teletypes and simulators (`--sim`) share one network.
Like the photo relay, stations only make outgoing requests, so a station on
any home or museum network can take part.

```
910 4271 ──telex for 710 1672──▶ teletype-station.vercel.app ◀──"anything for 710 1672?"── 710 1672
```

**Numbers and answerbacks.** As on the real network, the exchange assigns each
station a number: an area code and four figures, such as `910 4271`. Each
station also has an **answerback**, the name set on the answerback drum of a
real machine: up to 20 characters, starting with the number's last four
figures, such as `4271 MUSEUM SEA`. Dialing a number prints the far station's
answerback before anything is typed, so the sender knows they have the right
machine; the station also answers WRU with it.

The operator can change the answerback, the name (up to 40 characters, found
by directory enquiry) and the place (up to 40) at any time: SETTINGS, T, A. A
value that is too long is refused and asked for again, never cut short. After
a new name, the station offers an answerback made from it. Names need not be
unique; the number and the answerback's figures are what identify a station.

| Area code | Region |
|---|---|
| 710 / 810 / 910 | North America: east / central / west |
| 210 | Latin America |
| 310 | Europe |
| 410 | Africa and the Middle East |
| 510 | Asia |
| 610 | Oceania |

These are the network's own codes, in the style of the TWX codes.

**Joining**, once, on the station's computer:

```
ttystation telex join --area 910 --name "MUSEUM OF FLIGHT" --place "SEATTLE, WASH."
```

Without `--area` it lists the codes and asks. Or join at the Teletype:
SETTINGS, then TELEX, then JOIN THE NETWORK. Either way, the station saves its
number, answerback (`--answerback` to choose your own) and a secret key to `[telex]` in
`config.toml`, and SEND A TELEX (under SEND A MESSAGE, key X) starts working.
Before a station joins, SEND A TELEX is still on the menu: it says the
station is not on the network yet and offers the printed guide to how telex
works. To take it off the menu, switch telex off (SETTINGS, T, O). The exchange stores only
a fingerprint of the key, so whoever holds `config.toml` is that station: keep
it private, like the relay token.

**At the Teletype**, SEND A TELEX offers:

- **SEND A TELEX:** dial a number. The far answerback prints, then the visitor
  types the telex, line by line; CAR RET on an empty line sends it, and this
  station's answerback prints as the signature. If the call cannot go through,
  the exchange answers with a service signal, as on the real network: `NP` (no
  such number) or `NA` (not admitted: the station does not take telexes from
  this one). If the far station is in its quiet hours, `ABS` (absent) prints
  and the telex waits for it.
- **YOUR DIRECTORY:** the stations this one has written to or heard from, added
  by themselves, most recent first, with their current answerback and who is
  on line, to dial from. The operator can give an entry a note, such as AUNT
  RUTH, or remove it, in SETTINGS. Notes are only
  in this directory: they never go to the exchange or into a telex.
- **DIRECTORY ENQUIRY:** look up listed stations by name or place. It finds
  matches, at most 10; there is no list of everyone.
- **HOW TELEX WORKS:** a printed guide (about 3 minutes) to numbers,
  answerbacks, service signals, ZCZC and NNNN, and operators' abbreviations.

**Receiving.** A telex prints as soon as the machine is free, with the bell:

```
ZCZC 0007  SAT DEC 5 2026 9:15 AM
FROM 910 4271  4271 MUSEUM SEA
TO   710 1672  1672 WORKSHOP BOS

COME TO THE SHOW SATURDAY.
ANN

NNNN
```

`ZCZC` and `NNNN` mark the start and end of a message, as on tape-relay
networks. When it has printed, the sending station prints `DELIVERED: YOUR
TELEX 0007 TO 710 1672 ... PRINTED THERE ...`. BREAK (or CAR RET) stops a
telex like any printout; it prints again later. The exchange keeps a telex for
up to 7 days while the station is off.

**A telex never interrupts.** One that arrives while the machine is printing
something else, or while a visitor is in a program or typing at the menu,
waits. It prints once the machine is back at the main menu with nobody
typing, within about 10 seconds. During quiet hours it waits until they end.

**Reprinting.** Once printed, a telex is deleted from the exchange. The
station keeps its own copy of the last 20 telexes it received, for up to 30
days (`telex.keep` and `telex.keep_days`; `keep = 0` keeps none). The copies
are in `telex-received.json` next to `config.toml`, readable only by the
computer's user. They are for the operator, behind the operator code:

- **SETTINGS, T, R** lists them by time and sender. Type a number to print one
  again, A for all (oldest first), K to change how many are kept, or C to clear
  them. A reprint says `COPY. FIRST PRINTED HERE ...` under its heading. BREAK
  stops a reprint and goes back to the list.
- **`ttystation telex inbox`** shows them on the computer's screen.

**Who may send to this station** is up to each station, in SETTINGS at the
Teletype (see [Settings at the Teletype](#settings-at-the-teletype)) or in
`[telex]` in `config.toml`:

| Setting | |
|---|---|
| `accept = "open"` | Anyone (the default). A station this one has never written to can send it 2 telexes a day, until this one writes back. |
| `accept = "known"` | Only stations this one has written to, and the approved list. |
| `accept = "approved"` | Only the approved list: for a display machine in a public place. |
| `approved = ["910 4271"]` | Always accepted. |
| `block = ["310 5555"]` | Never printed. The sender is not told: to them it looks sent. |
| `listed = false` | Not found by directory enquiry; only those given the number can dial it. |
| `quiet_hours = "22:00-07:00"` | Telexes wait until morning, and callers get `ABS`. Off by default. |
| `enabled = false` | Off the network. |

The station sends these settings to the exchange when it starts, and the
exchange enforces them, so a refused telex is never stored. Each station can
send 30 telexes an hour, 10 of them to any one station.

From the computer:

```
ttystation telex status                  # this station's number and settings, as the exchange has them
ttystation telex enquiry SEATTLE         # directory enquiry
ttystation telex directory               # this station's own directory
ttystation telex note 910 4271 AUNT RUTH # a note in it
ttystation telex inbox                   # copies of the telexes received here
ttystation telex held                    # web telegrams waiting for the operator
ttystation telex decline 1               # decline one of them
ttystation telex leave                   # take this station off the network
```

### Leaving the network

A station can always leave the network: SETTINGS, T, X at the Teletype, or
`ttystation telex leave` on the computer. It proves who it is with its own
station key, and the number must be typed again to confirm. The number is then
retired for good, so nobody else can ever have it, and telexes still waiting
for it are lost. The number and key are cleared from `config.toml`, and the
station can join again with a new number.

**Removing another station** is for the exchange's owner only, to deal with
abuse. It is done on the computer, never at a Teletype, and it uses its own
secret, `EXCHANGE_OWNER_TOKEN`. That is not the relay token, and other
stations never need the relay token anyway, so nobody else can remove
stations:

```
ttystation telex remove 910 4271         # asks for EXCHANGE_OWNER_TOKEN, without showing it
```

With no `EXCHANGE_OWNER_TOKEN` set in Vercel, nobody can remove another
station. To set it, add `EXCHANGE_OWNER_TOKEN` in Vercel (Settings,
Environment Variables) with a long random value, different from
`STATION_TOKEN`, and redeploy. Keep it in a password manager, not in
`config.toml`.

The exchange is `/api/telex` on the same site as the photo relay
(`ttystation/exchange.py`), using the same Upstash storage: nothing more to set
up. To try it without Vercel, run the local relay and two simulated stations,
each with its own folder (the directory file is kept next to `config.toml`):

```
python -m ttystation.relay_server --port 3000 --token TEST --owner-token OWNERTEST
# a/config.toml and b/config.toml, each with: [telex] url = "http://localhost:3000"
ttystation telex join --area 910 --config a/config.toml
ttystation telex join --area 710 --config b/config.toml
ttystation --sim --config a/config.toml    # and in another window, b/config.toml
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
4. Asks for the station name, the town for the weather, the Wi-Fi name and,
   for the hosted site's owner only, the relay token (all optional).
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
  settings.py     SETTINGS at the Teletype: the menu and telex settings
  settings_editor.py  Every other setting at the Teletype, checked before saving
  trial.py        Machine changes tried first, put back if not confirmed
  ports.py        Finding and opening the interface's serial port
  service.py      Unattended running: supervisor, and macOS/Linux/Windows services
scripts/          One-line installers (also served at teletype-station.vercel.app)
  jobs.py         Photo pairing codes, job validation
  webserver.py    Photo web page and job API (optional web extra)
  relay_server.py The hosted relay (Vercel Functions in api/ use it)
  relay_client.py Station side of the relay, Wi-Fi fallback
  ratelimit.py    Per-visitor limits, shared by both servers
  web/            The photo page, the telegram page and the delivery page: HTML, CSS, JS
  telegram_form.py The typed telegram blank (heading box, date line, word count)
  telegrams.py    Telegrams at the station: typing them, delivery slips, holding web ones
  wordfilter.py   The profanity filter
  programs/       About, news, weather, telegram, photo, games (hangman, guess, tick-tack-toe,
                  1929 stock market, front page, wolfpack), name banner, name in Baudot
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
