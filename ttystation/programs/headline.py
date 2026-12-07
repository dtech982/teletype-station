"""Make the Front Page: headline mad libs.

The machine asks for five words, then types a newspaper front page with
them: the paper's name, the date line, a banner headline, a deck under it
and a short story from the wire, between tear lines to take home.

    THE TELETYPE STATION GAZETTE
    ------------------------------------------------------------------------
    VOL. 1  NO. 340        SAN JOSE, CALIF., SUN. DEC. 6, 2026     FIVE CENTS
    ------------------------------------------------------------------------
                                E X T R A
          G I R A F F E   E L E C T E D   M A Y O R   O F   P A R I S
               LANDSLIDE STUNS EXPERTS: ADA CONCEDES AT MIDNIGHT

    PARIS, DEC. 6 (TELETYPE) -- IN THE UPSET OF THE CENTURY, ...

A story is three parts with blanks in braces:

    {NAME}    a person          {A_THING}   the thing, with A or AN
    {PLACE}   a city or town    {A_ANIMAL}  the animal, with A or AN
    {ANIMAL}  an animal         {NUMBER}    a number the machine picks
    {THING}   a thing           {STATION}   the station's name
    {ACTION}  a verb ending in ED (JUMPED)

Under the story, IN OTHER NEWS has a few one-line headlines (briefs) made
from the same words: [headline] briefs says how many (3; 0 for none).

A station adds its own in config.toml, under [headline]:

    [[headline.stories]]
    headline = "{ANIMAL} OPENS BAKERY IN {PLACE}"
    deck = "LINE AROUND THE BLOCK; {NAME} BUYS FIRST LOAF"
    story = "{PLACE}, {DATE} (TELETYPE) -- ..."

    brief_headlines = ["{NAME} OPENS {THING} MUSEUM"]   (more briefs)

{DATE} is today, as a wire story dates it (DEC. 6). Every word a visitor
types goes through the station's word filter ([telegram] filter), since a
front page is made to be shown around.
"""

from __future__ import annotations

import logging
import random
import re
import textwrap
from datetime import datetime

from ..terminal import Teletype
from ..text import sanitize
from .base import Program
from .games import IDLE_MESSAGE

log = logging.getLogger(__name__)

# The five questions: (blank, what is asked, words the editor picks if none is given)
QUESTIONS = (
    ("NAME", "A PERSON'S NAME: ", ("AUNT MAVIS", "THE MAYOR", "UNCLE WALT", "DR. PEABODY")),
    ("PLACE", "A CITY OR TOWN: ", ("PEORIA", "KALAMAZOO", "TIMBUKTU", "PARIS")),
    ("ANIMAL", "AN ANIMAL: ", ("GIRAFFE", "WALRUS", "PENGUIN", "BADGER")),
    ("THING", "A THING (LIKE A TEAPOT): ", ("TEAPOT", "ACCORDION", "PICKLE", "UMBRELLA")),
    ("ACTION", "A VERB ENDING IN ED (LIKE JUMPED): ", ("JUGGLED", "TICKLED", "LASSOED",
                                                       "SERENADED")),
)

BLANKS = {"NAME", "PLACE", "ANIMAL", "THING", "ACTION", "A_THING", "A_ANIMAL", "NUMBER",
          "STATION", "DATE"}

STORIES: tuple[dict[str, str], ...] = (
    {"headline": "{ANIMAL} ELECTED MAYOR OF {PLACE}",
     "deck": "LANDSLIDE STUNS EXPERTS: {NAME} CONCEDES AT MIDNIGHT",
     "story": "{PLACE}, {DATE} (TELETYPE) -- IN THE UPSET OF THE CENTURY, {A_ANIMAL} WAS SWORN "
              "IN AS MAYOR TODAY AFTER WINNING BY {NUMBER} VOTES. ITS FIRST ORDER: {A_THING} "
              "IN EVERY HOME BY CHRISTMAS."},
    {"headline": "{NAME} {ACTION} THE MOON",
     "deck": "ASTRONOMERS BAFFLED: TELESCOPES SOLD OUT IN {PLACE}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- WITNESSES SAY {NAME} {ACTION} THE MOON AT 9:14 "
              "LAST NIGHT, USING NOTHING BUT {A_THING}. 'I SIMPLY HAD A FEELING,' {NAME} TOLD "
              "THIS NEWSPAPER."},
    {"headline": "GIANT {THING} SIGHTED OVER {PLACE}",
     "deck": "CITIZENS TAKE TO ROOFTOPS: LOCAL {ANIMAL} REFUSES TO COMMENT",
     "story": "{PLACE}, {DATE} (TELETYPE) -- {A_THING} SOME {NUMBER} FEET ACROSS HUNG OVER "
              "MAIN STREET FOR AN HOUR TODAY. {NAME}, WHO SAW IT FIRST, SAYS IT WINKED."},
    {"headline": "{ANIMAL} {ACTION} FIRST NATIONAL BANK",
     "deck": "BOLD DAYLIGHT CAPER IN {PLACE}: GETAWAY ON {A_THING}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- POLICE ARE SEEKING {A_ANIMAL} WHO {ACTION} THE "
              "FIRST NATIONAL BANK AT NOON AND FLED WITH {NUMBER} DOLLARS. {NAME}, A TELLER, "
              "CALLED IT 'VERY POLITE ABOUT THE WHOLE THING.'"},
    {"headline": "{NAME} CROWNED KING OF {PLACE}",
     "deck": "CORONATION FEATURES {A_THING} AND {A_ANIMAL}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- BEFORE A CROWD OF {NUMBER}, {NAME} WAS CROWNED "
              "TODAY WITH {A_THING} IN PLACE OF A CROWN. THE ROYAL {ANIMAL} WILL SERVE AS "
              "PRIME MINISTER."},
    {"headline": "{THING} STORM HITS {PLACE}",
     "deck": "WEATHER BUREAU CAUGHT NAPPING: {NAME} SAW IT COMING",
     "story": "{PLACE}, {DATE} (TELETYPE) -- IT RAINED {THING}S FOR {NUMBER} MINUTES THIS "
              "MORNING. SCHOOLS CLOSED AND ONE {ANIMAL} WAS SEEN DANCING IN THE STREET."},
    {"headline": "SCIENTISTS: {ANIMAL} SMARTER THAN {NAME}",
     "deck": "{PLACE} UNIVERSITY STUDY RAISES EYEBROWS",
     "story": "{PLACE}, {DATE} (TELETYPE) -- AFTER {NUMBER} DAYS OF TESTS, PROFESSORS FOUND "
              "THAT {A_ANIMAL} BEAT {NAME} AT CHECKERS, ARITHMETIC AND BUILDING {A_THING}. "
              "{NAME} HAS ASKED FOR A REMATCH."},
    {"headline": "{NAME} SAILS TO {PLACE} IN {A_THING}",
     "deck": "VOYAGE OF {NUMBER} DAYS ENDS IN TRIUMPH",
     "story": "{PLACE}, {DATE} (TELETYPE) -- CROWDS CHEERED AS {NAME} STEPPED ASHORE TODAY "
              "FROM {A_THING}, WITH ONLY {A_ANIMAL} FOR A CREW. 'IT LEAKED A LITTLE,' "
              "{NAME} SAID."},
    {"headline": "{THING} DECLARED NATIONAL TREASURE",
     "deck": "{PLACE} CELEBRATES: {NAME} WEEPS WITH JOY",
     "story": "{PLACE}, {DATE} (TELETYPE) -- CONGRESS VOTED {NUMBER} TO 1 TODAY TO MAKE THE "
              "{THING} A NATIONAL TREASURE. THE ONE VOTE AGAINST WAS CAST BY {A_ANIMAL}."},
    {"headline": "{ANIMAL} SETS LAND SPEED RECORD",
     "deck": "{ACTION} {NUMBER} MILES AN HOUR NEAR {PLACE}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- TIMEKEEPERS COULD NOT BELIEVE THEIR WATCHES "
              "TODAY AS {A_ANIMAL} STREAKED ACROSS THE SALT FLATS. ITS TRAINER, {NAME}, "
              "CREDITS A DIET OF {THING}S."},
    {"headline": "HOLLYWOOD SIGNS {ANIMAL} FOR PICTURE",
     "deck": "{NAME} TO CO-STAR IN 'THE {THING} OF {PLACE}'",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE STUDIO PAID {NUMBER} THOUSAND DOLLARS FOR "
              "THE {ANIMAL}, WHO {ACTION} ITS SCREEN TEST. {NAME} WILL PLAY ITS LOYAL "
              "SIDEKICK."},
    {"headline": "{PLACE} TRADES CITY HALL FOR {A_THING}",
     "deck": "COUNCIL VOTE CALLED 'A BARGAIN' BY {NAME}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE CITY GAVE UP ITS {NUMBER}-ROOM CITY HALL "
              "TODAY IN EXCHANGE FOR ONE {THING}. MEETINGS WILL BE HELD IN A BARN, AT THE "
              "INVITATION OF A LOCAL {ANIMAL}."},
    {"headline": "TELETYPE {ACTION} BY {NAME}",
     "deck": "{STATION} MACHINE TYPES {NUMBER} WORDS WITHOUT A STOP",
     "story": "{PLACE}, {DATE} (TELETYPE) -- OPERATORS AT {STATION} REPORT THAT {NAME} "
              "{ACTION} THE TELETYPE TODAY. THE MACHINE REPLIED WITH A POEM ABOUT {A_THING} "
              "AND {A_ANIMAL}."},
    {"headline": "MYSTERY {ANIMAL} {ACTION} CITY HALL",
     "deck": "MAYOR HIDES IN {THING}: {NAME} CALLED IN",
     "story": "{PLACE}, {DATE} (TELETYPE) -- NO ONE KNOWS WHERE IT CAME FROM, BUT {A_ANIMAL} "
              "{ACTION} CITY HALL FOR {NUMBER} MINUTES TODAY. {NAME}, THE TOWN'S ONLY "
              "DETECTIVE, IS ON THE CASE."},
    {"headline": "{NAME} WINS WORLD'S FAIR",
     "deck": "{THING} OF TOMORROW DAZZLES {PLACE}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- JUDGES GAVE FIRST PRIZE TODAY TO {NAME} FOR "
              "{A_THING} THAT RUNS ON PEANUTS. {NUMBER} VISITORS LINED UP TO SEE IT, AND ONE "
              "{ANIMAL}."},
    {"headline": "{ANIMAL} OPENS BAKERY IN {PLACE}",
     "deck": "LINE AROUND THE BLOCK: {NAME} BUYS FIRST LOAF",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE NEW BAKERY SOLD {NUMBER} PIES BY NOON. THE "
              "SECRET, SAYS THE {ANIMAL}, IS A PINCH OF {THING} IN EVERY CRUST."},
    {"headline": "{NAME} {ACTION} ALL THE WAY TO {PLACE}",
     "deck": "RECORD TRIP OF {NUMBER} MILES: {ANIMAL} RIDES ALONG",
     "story": "{PLACE}, {DATE} (TELETYPE) -- WEARY BUT SMILING, {NAME} ARRIVED HERE TODAY "
              "AFTER A JOURNEY NO ONE THOUGHT POSSIBLE. ASKED THE SECRET, {NAME} HELD UP "
              "{A_THING}."},
    {"headline": "{THING} SHARES SOAR ON WALL STREET",
     "deck": "{NAME} A MILLIONAIRE BY LUNCH",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE PRICE OF ONE {THING} ROSE {NUMBER} DOLLARS "
              "TODAY AFTER A TIP FROM {A_ANIMAL}. BROKERS {ACTION} IN THE AISLES."},
    {"headline": "{PLACE} BUILDS WORLD'S LARGEST {THING}",
     "deck": "{NUMBER} FEET TALL: VISIBLE FROM SPACE, SAYS {NAME}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- AFTER {NUMBER} DAYS OF WORK, THE TOWN UNVEILED "
              "ITS GIANT {THING} TODAY. {A_ANIMAL} CUT THE RIBBON."},
    {"headline": "{NAME} AND {ANIMAL} TO WED",
     "deck": "SOCIETY WEDDING OF THE YEAR SET FOR {PLACE}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- {NUMBER} GUESTS ARE EXPECTED. THE COUPLE MET "
              "WHEN THE {ANIMAL} {ACTION} {NAME} AT A DANCE. GIFTS OF {A_THING} ARE REQUESTED."},

    # The sports page
    {"headline": "{ANIMAL} HOMERS IN WORLD SERIES",
     "deck": "{PLACE} WINS IT ALL IN THE NINTH: {NAME} FAINTS IN BLEACHERS",
     "story": "{PLACE}, {DATE} (TELETYPE) -- WITH TWO OUT AND THE BASES LOADED, {A_ANIMAL} "
              "PINCH-HITTING FOR THE HOME TEAM SENT THE BALL {NUMBER} FEET INTO THE CHEAP SEATS. "
              "THE UMPIRE THREW HIS MASK IN THE AIR, AND {NAME} HAD TO BE REVIVED WITH {A_THING}."},
    {"headline": "{NAME} KAYOES {ANIMAL} IN THIRD",
     "deck": "FIGHT OF THE CENTURY: {NUMBER} PACK {PLACE} GARDEN",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE BELL HAD HARDLY RUNG WHEN {NAME} {ACTION} THE "
              "CHALLENGER, AND BY THE THIRD ROUND IT WAS OVER. FANS LISTENING ON THE RADIO HEARD "
              "ONLY A SOUND LIKE {A_THING} FALLING DOWN STAIRS."},
    {"headline": "DANCE MARATHON ENTERS DAY {NUMBER}",
     "deck": "{NAME} AND PARTNER, {A_ANIMAL}, STILL ON THEIR FEET IN {PLACE}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE BAND HAS GONE HOME TWICE AND THE PIANIST IS "
              "ASLEEP AT THE KEYS, BUT THE LAST COUPLE WILL NOT QUIT. THE SECRET, {NAME} SAYS, IS "
              "{A_THING} IN EACH SHOE. THE PRIZE IS 50 DOLLARS."},
    {"headline": "{NAME} SITS ON FLAGPOLE {NUMBER} HOURS",
     "deck": "{PLACE} CROWD SENDS UP SANDWICHES IN {A_THING}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- HIGH ABOVE THE GRAND HOTEL, {NAME} WAVED TO "
              "THOUSANDS TODAY AND SAID THE VIEW WAS 'SWELL.' A FRIENDLY {ANIMAL} HAS CLIMBED UP "
              "TWICE TO KEEP {NAME} COMPANY."},

    # Wings and wireless
    {"headline": "{NAME} FLIES ATLANTIC ALONE",
     "deck": "LANDS AT {PLACE} AFTER {NUMBER} HOURS IN THE 'FLYING {THING}'",
     "story": "{PLACE}, {DATE} (TELETYPE) -- A CROWD BROKE THROUGH THE FENCES TONIGHT AS {NAME} "
              "CLIMBED DOWN FROM THE LITTLE MONOPLANE. 'I STAYED AWAKE BY TALKING TO MY {ANIMAL},' "
              "{NAME} SAID. THE ONLY FOOD ABOARD WAS {A_THING}."},
    {"headline": "GIANT AIRSHIP MOORS IN {PLACE}",
     "deck": "{NUMBER} PASSENGERS, ONE {ANIMAL}: CAPTAIN {NAME} CALLS TRIP 'SMOOTH AS SILK'",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE ZEPPELIN, LONGER THAN THREE CITY BLOCKS, TIED "
              "UP TO THE COURTHOUSE STEEPLE THIS MORNING. PASSENGERS DINED ON {THING} SOUP AND "
              "DANCED ALL THE WAY ACROSS THE OCEAN."},
    {"headline": "{ANIMAL} SINGS ON NATIONWIDE RADIO",
     "deck": "{NUMBER} THOUSAND TELEGRAMS POUR IN: SPONSOR'S {THING} SALES SOAR",
     "story": "{PLACE}, {DATE} (TELETYPE) -- BROADCASTING FROM THE HOTEL BALLROOM, {A_ANIMAL} "
              "SANG THREE SONGS LAST NIGHT AND {ACTION} THE ANNOUNCER. THE HOST, {NAME}, "
              "PROMISES MORE NEXT WEEK: SAME TIME, SAME STATION."},
    {"headline": "RADIO PLAY PANICS {PLACE}",
     "deck": "LISTENERS FLEE 'INVASION' OF GIANT {ANIMAL}S: {NAME} HIDES IN {A_THING}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- HUNDREDS TOOK TO THE ROADS LAST NIGHT WHEN A "
              "RADIO DRAMA REPORTED {NUMBER} GIANT {ANIMAL}S MARCHING ON THE CITY. THE STATION "
              "SAYS IT WAS ONLY A PLAY, AND HAS APOLOGIZED."},
    {"headline": "TELEVISION COMES TO {PLACE}",
     "deck": "FIRST PICTURE ON THE SCREEN: {A_ANIMAL} EATING {A_THING}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- A CROWD OF {NUMBER} SQUINTED AT A SCREEN THE SIZE "
              "OF A POSTCARD TODAY AS PICTURES ARRIVED THROUGH THE AIR. {NAME}, WHO BUILT THE SET "
              "IN A GARAGE, PROMISES 'ONE IN EVERY PARLOR BY 1950.'"},

    # Police and prohibition
    {"headline": "DRY AGENTS RAID {PLACE} SPEAKEASY",
     "deck": "{NUMBER} CASES OF BATHTUB GIN POURED IN GUTTER",
     "story": "{PLACE}, {DATE} (TELETYPE) -- AGENTS BROKE DOWN A DOOR DISGUISED AS {A_THING} "
              "LAST NIGHT AND FOUND {NUMBER} GUESTS AND A PIANO-PLAYING {ANIMAL}. THE PASSWORD, "
              "{NAME} ADMITTED, WAS '{THING}.'"},
    {"headline": "{NAME} NAMED PUBLIC ENEMY NO. 1",
     "deck": "G-MEN SAY GANG HID LOOT IN {A_THING} NEAR {PLACE}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- FEDERAL AGENTS SAY {NAME} HAS {ACTION} {NUMBER} "
              "BANKS IN THE STATE, ESCAPING EACH TIME IN A BLACK SEDAN DRIVEN BY {A_ANIMAL}. A "
              "REWARD OF 5,000 DOLLARS IS OFFERED."},

    # Weather and the land
    {"headline": "BLACK BLIZZARD BURIES {PLACE}",
     "deck": "DUST STORM {NUMBER} MILES WIDE: NOON AS DARK AS MIDNIGHT",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE SKY TURNED BLACK AT NOON TODAY AND STAYED "
              "THAT WAY FOR HOURS. {NAME} SWEPT DUST FROM THE PORCH WITH {A_THING}, AND ONE "
              "{ANIMAL} WAS FOUND SAFE IN THE CELLAR."},
    {"headline": "RIVER RISES: {PLACE} TAKES TO BOATS",
     "deck": "{NAME} ROWS TO WORK IN {A_THING}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE RIVER STOOD {NUMBER} INCHES OVER MAIN STREET "
              "TONIGHT. THE GROCER IS DELIVERING BY CANOE, AND {A_ANIMAL} HAS TAKEN OVER THE "
              "BANDSTAND."},
    {"headline": "{NAME}'S {ANIMAL} WINS BLUE RIBBON",
     "deck": "{PLACE} COUNTY FAIR: JUDGES CALL IT 'A FINE ANIMAL, MOSTLY'",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE PRIZE {ANIMAL} WEIGHED IN AT {NUMBER} POUNDS "
              "AND {ACTION} TWO OF THE JUDGES. {NAME} ALSO TOOK SECOND PLACE IN PRESERVES FOR "
              "{A_THING} IN A JAR."},

    # Science and discovery
    {"headline": "{NAME} INVENTS TALKING {THING}",
     "deck": "PATENT OFFICE STUMPED: CROWDS AT {PLACE} EXPOSITION",
     "story": "{PLACE}, {DATE} (TELETYPE) -- BEFORE {NUMBER} WITNESSES, THE {THING} RECITED THE "
              "GETTYSBURG ADDRESS AND {ACTION} A PASSING {ANIMAL}. 'NEXT YEAR, EVERY HOME WILL "
              "HAVE ONE,' {NAME} SAID."},
    {"headline": "{NAME} REACHES THE SOUTH POLE",
     "deck": "WORD COMES TO {PLACE} BY WIRELESS: SLED PULLED BY {NUMBER} {ANIMAL}S",
     "story": "{PLACE}, {DATE} (BY WIRELESS) -- AFTER {NUMBER} DAYS ON THE ICE, {NAME} PLANTED "
              "THE FLAG AT THE BOTTOM OF THE WORLD TODAY AND CELEBRATED WITH {A_THING}. THE "
              "{ANIMAL}S ARE SAID TO BE IN GOOD SPIRITS."},
    {"headline": "BONES OF GIANT {ANIMAL} DUG UP",
     "deck": "{NUMBER} MILLION YEARS OLD, FOUND UNDER {PLACE} DRUGSTORE",
     "story": "{PLACE}, {DATE} (TELETYPE) -- WORKMEN DIGGING A NEW CELLAR STRUCK BONES TODAY "
              "THAT {NAME} OF THE MUSEUM SAYS BELONG TO {A_ANIMAL} AS BIG AS A STREETCAR. IT "
              "APPEARS TO HAVE DIED HOLDING {A_THING}."},

    # Hard times and a new deal
    {"headline": "{PLACE} BANK PAYS OUT IN {THING}S",
     "deck": "CASH RUNS SHORT: {NAME} WHEELS SAVINGS HOME",
     "story": "{PLACE}, {DATE} (TELETYPE) -- WITH NO DOLLARS LEFT IN THE VAULT, THE BANK PAID "
              "DEPOSITORS TODAY IN {THING}S, {NUMBER} FOR EACH DOLLAR. THE GROCER WILL TAKE THEM. "
              "THE {ANIMAL} AT THE FEED STORE WILL NOT."},
    {"headline": "PRESIDENT SPEAKS ON {THING}S",
     "deck": "FIRESIDE CHAT HEARD IN {NUMBER} THOUSAND {PLACE} HOMES",
     "story": "{PLACE}, {DATE} (TELETYPE) -- FAMILIES GATHERED AROUND THE RADIO TONIGHT TO "
              "HEAR THE PRESIDENT SAY THE ONLY THING WE HAVE TO FEAR IS {THING}S THEMSELVES. "
              "{NAME} CALLED IT 'A TONIC.' {A_ANIMAL} SLEPT THROUGH IT."},
    {"headline": "NEW MURAL SHOWS {ANIMAL} AT WORK",
     "deck": "{PLACE} POST OFFICE UNVEILS WPA PAINTING BY {NAME}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- {NUMBER} SQUARE FEET OF WALL NOW SHOW {A_ANIMAL} "
              "BUILDING A DAM WITH {A_THING}. THE POSTMASTER CALLS IT 'STIRRING.' STAMPS ARE "
              "STILL THREE CENTS."},

    # Society, stage and travel
    {"headline": "DEBUTANTE BALL HONORS {NAME}",
     "deck": "{PLACE} SOCIETY TURNS OUT: GOWNS TRIMMED WITH {THING}S",
     "story": "{PLACE}, {DATE} (TELETYPE) -- {NUMBER} GUESTS DANCED THE FOX TROT UNTIL DAWN TO "
              "A TEN-PIECE ORCHESTRA. THE SURPRISE OF THE EVENING WAS {A_ANIMAL} IN WHITE TIE, "
              "WHO {ACTION} THE HOSTESS."},
    {"headline": "CIRCUS COMES TO {PLACE}",
     "deck": "{NAME} SHOT FROM CANNON, LANDS IN {A_THING}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE BIG TOP WENT UP AT DAWN, AND BY THE EVENING "
              "SHOW {NUMBER} CHILDREN HAD SEEN {A_ANIMAL} WALK THE HIGH WIRE. THE STRONGMAN "
              "{ACTION} A PIANO."},
    {"headline": "S.S. {THING} SETS OCEAN RECORD",
     "deck": "LINER DOCKS AT {PLACE} IN {NUMBER} HOURS: {NAME} ABOARD",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE FASTEST LINER AFLOAT TIED UP TODAY WITH ITS "
              "BAND PLAYING. THE CAPTAIN CREDITS {A_ANIMAL} IN THE ENGINE ROOM. {NAME}, IN FIRST "
              "CLASS, NEVER LEFT THE DINING SALOON."},
    {"headline": "STREAMLINER RACES TO {PLACE}",
     "deck": "{NUMBER} MILES WITHOUT A STOP: ENGINEER {NAME} AT THE THROTTLE",
     "story": "{PLACE}, {DATE} (TELETYPE) -- THE SILVER TRAIN FLASHED THROUGH TOWN AT DAWN SO "
              "FAST THAT {A_ANIMAL} ON THE PLATFORM WAS LEFT SPINNING. THE DINING CAR SERVED "
              "{THING}S A LA KING."},

    # The home front
    {"headline": "{PLACE} SCRAP DRIVE TOPS {NUMBER} TONS",
     "deck": "{NAME} GIVES {A_THING}: {ANIMAL} VOLUNTEERS, IS SENT HOME",
     "story": "{PLACE}, {DATE} (TELETYPE) -- OLD POTS, BED SPRINGS AND ONE {THING} WERE PILED "
              "HIGHER THAN THE SCHOOLHOUSE TODAY. 'EVERY BIT HELPS,' SAID {NAME}, WHO {ACTION} THE "
              "PILE FOR LUCK."},
    {"headline": "VICTORY GARDEN GROWS GIANT {THING}",
     "deck": "{NAME} OF {PLACE} CREDITS {A_ANIMAL}",
     "story": "{PLACE}, {DATE} (TELETYPE) -- IT TOOK {NUMBER} NEIGHBORS TO LIFT IT OVER THE "
              "FENCE. THE COUNTY AGENT SAYS NOTHING LIKE IT HAS GROWN HERE BEFORE. RATION POINTS "
              "ARE NOT NEEDED TO ADMIRE IT."},
)

# IN OTHER NEWS: one-line headlines under the main story, the same words used again.
BRIEFS = (
    "{THING} PRICES DOUBLE IN {PLACE}",
    "{NAME} DENIES ALL KNOWLEDGE OF {ANIMAL}",
    "{ANIMAL} SPOTTED BUYING {A_THING}",
    "{PLACE} HOLDS PARADE FOR {NAME}",
    "LOCAL {ANIMAL} WINS SPELLING BEE",
    "{THING} SHORTAGE: STORES SOLD OUT",
    "{NAME} TO WRITE BOOK ABOUT {THING}",
    "POLICE SEEK MAN WHO {ACTION} {A_THING}",
    "{PLACE} ZOO GETS SECOND {ANIMAL}",
    "{NAME} SAYS {PLACE} 'FINE THIS TIME OF YEAR'",
    "WEATHER: CLOUDY, CHANCE OF {THING}",
    "{ANIMAL} RUNS FOR CONGRESS",
    "{NAME} {ACTION} AGAIN: NEIGHBORS COMPLAIN",
    "{THING} FOUND IN TIME CAPSULE",
    "{PLACE} BANS {THING} ON SUNDAYS",
    "{ANIMAL} LEARNS TO TYPE: SEEKS JOB HERE",
    "SPORTS: {PLACE} BEATS {ANIMAL}S {NUMBER} TO 0",
    "{NAME} ELECTED CAPTAIN OF {THING} CLUB",
    "NEW DANCE CRAZE: 'THE {ANIMAL}'",
    "{NUMBER} {ANIMAL}S LOOSE ON MAIN STREET",
    # From every desk in the newsroom
    "BOXING: {NAME} OUTPOINTS {ANIMAL} IN TEN",
    "RACING: {THING} WINS BY A NOSE AT {PLACE} DOWNS",
    "FINANCIAL: {THING} STOCK UP {NUMBER} POINTS",
    "WALL STREET: {THING} FUTURES SLUMP",
    "SOCIETY: {NAME} WEARS {A_THING} TO THE OPERA",
    "RADIO TONIGHT: THE {THING} HOUR, 8 P.M.",
    "AT THE BIJOU: 'THE {ANIMAL} FROM {PLACE}'",
    "AIRMAIL NOW REACHES {PLACE} IN {NUMBER} HOURS",
    "POLICE BLOTTER: {THING} STOLEN FROM CITY HALL",
    "DRY AGENTS SEIZE {NUMBER} CASES OF {THING} GIN",
    "FARM REPORT: {ANIMAL} PRICES STEADY",
    "CLASSIFIED: LOST, ONE {ANIMAL}. ANSWERS TO {NAME}",
    "CLASSIFIED: WANTED, USED {THING}. NO CRANKS",
    "LETTERS: {NAME} SAYS RADIO IS RUINING THE YOUNG",
    "HOUSEHOLD HINTS: CLEAN YOUR {THING} WITH VINEGAR",
    "HOROSCOPE: AVOID {ANIMAL}S THIS WEEK",
    "FUNNIES: '{NAME} AND THE {ANIMAL}' NOW IN COLOR",
    "NEW HIT SONG: 'I'M SWEET ON A {ANIMAL}'",
    "{NAME} BUYS {NUMBER} WAR BONDS",
    "RATIONING: ONE {THING} PER FAMILY",
    "SCHOOLS: {PLACE} PUPILS {ACTION} THE PRINCIPAL",
    "TRAVEL: SEE {PLACE} BY MOTOR COACH",
)

MIN_WIDTH = 40


def with_article(word: str) -> str:
    """APPLE -> AN APPLE, TEAPOT -> A TEAPOT."""
    if not word:
        return word
    return f"{'AN' if word[0] in 'AEIOU' else 'A'} {word}"


def fill(template: str, words: dict[str, str]) -> str:
    """The template with its blanks filled; an unknown blank is left out."""
    return " ".join(re.sub(r"\{([A-Z_]+)\}", lambda m: words.get(m.group(1), ""), template).split())


def letter_spaced(text: str) -> str:
    """GIRAFFE WINS -> G I R A F F E   W I N S"""
    return "   ".join(" ".join(word) for word in text.split())


def centred(text: str, width: int) -> str:
    return (" " * max(0, (width - len(text)) // 2) + text).rstrip()


def front_page(story: dict[str, str], words: dict[str, str], width: int, paper: str,
               place: str = "", when: datetime | None = None, number: int = 0,
               briefs: list[str] | tuple[str, ...] = ()) -> list[str]:
    """The front page as lines to type. briefs: one-line headlines for IN
    OTHER NEWS, under the main story."""
    when = when or datetime.now()
    words = {**words, "DATE": f"{when:%b}. {when.day}".upper()}
    headline = fill(story["headline"], words)
    deck = fill(story.get("deck", ""), words)
    text = fill(story["story"], words)
    rule = "-" * width
    lines = [centred(paper, width), rule]
    left = f"VOL. 1  NO. {number or when.timetuple().tm_yday}"
    middle = f"{place + ', ' if place else ''}{when:%a}. {when:%b}. {when.day}, {when.year}".upper()
    right = "FIVE CENTS"
    if len(left) + len(middle) + len(right) + 4 <= width:
        gap = width - len(left) - len(middle) - len(right)
        lines.append(left + " " * (gap // 2) + middle + " " * (gap - gap // 2) + right)
    else:
        lines.append(centred(middle, width))
    lines += [rule, "", centred("E X T R A", width), ""]
    spaced = letter_spaced(headline)
    if len(spaced) <= width:
        lines.append(centred(spaced, width))
    else:
        lines += [centred(row, width) for row in textwrap.wrap(headline, width)]
    if deck:
        lines += [centred(row, width) for row in textwrap.wrap(deck, max(MIN_WIDTH - 4, width - 12))]
    lines.append("")
    lines += textwrap.wrap(text, width)
    lines += ["", centred(f"(CONTINUED ON PAGE {random.randint(2, 12)})", width)]
    if briefs:
        lines += ["", "IN OTHER NEWS"]
        for brief in briefs:
            lines += textwrap.wrap(fill(brief, words), width, initial_indent="  ",
                                   subsequent_indent="    ")
    lines.append(rule)
    return lines


def pick_briefs(count: int, own: object = (), only_mine: bool = False) -> list[str]:
    """count different IN OTHER NEWS headlines, the station's own among them."""
    mine = [str(b).upper() for b in (own if isinstance(own, list) else []) if isinstance(b, str) and b.strip()]
    pool = mine if only_mine and mine else list(BRIEFS) + mine
    return random.sample(pool, min(max(0, count), len(pool)))


def checked_stories(raw: object) -> list[dict[str, str]]:
    """A station's own stories from config.toml, those that are usable."""
    out = []
    for i, story in enumerate(raw if isinstance(raw, list) else []):
        if not (isinstance(story, dict) and isinstance(story.get("headline"), str)
                and isinstance(story.get("story"), str)
                and isinstance(story.get("deck", ""), str)):
            log.warning("headline.stories[%d] needs headline and story (and may have deck)", i + 1)
            continue
        out.append({k: str(story.get(k, "")).upper() for k in ("headline", "deck", "story")})
    return out


class HeadlineProgram(Program):
    key = "F"
    title = "MAKE THE FRONT PAGE"

    def stories(self) -> list[dict[str, str]]:
        mine = checked_stories(self.settings.get("stories"))
        if self.settings.get("only_mine") and mine:
            return mine
        return list(STORIES) + mine

    def run(self, tty: Teletype) -> None:
        timeout = self.settings.get("idle_timeout", 300)
        tty.paragraph("STOP THE PRESSES. GIVE THE EDITOR FIVE WORDS AND THIS MACHINE TYPES "
                      "TOMORROW'S FRONT PAGE. CAR RET ALONE AND THE EDITOR PICKS ONE.")
        words = self.ask_words(tty, timeout)
        if words is None:
            tty.line(IDLE_MESSAGE)
            return
        words.update(A_THING=with_article(words["THING"]), A_ANIMAL=with_article(words["ANIMAL"]),
                     NUMBER=str(random.choice((3, 7, 12, 40, 99, 212, 500, 1000, 4000))),
                     STATION=self.config["station"]["name"])
        from ..telegrams import station_place
        paper = self.settings.get("paper") or f"THE {self.config['station']['name']} GAZETTE"
        briefs = pick_briefs(int(self.settings.get("briefs", 3)), self.settings.get("brief_headlines"),
                             bool(self.settings.get("only_mine")))
        lines = front_page(random.choice(self.stories()), words, tty.width,
                           sanitize(str(paper).upper(), tty.charset), station_place(self.config),
                           briefs=briefs)
        tty.newline()
        tty.line("SENDING IT TO PRESS... PRINTING.")
        tty.newline()
        tty.tear_top()
        for line in lines:
            tty.line(sanitize(line, tty.charset).rstrip())
        tty.tear(self.settings.get("feed_lines", 6))
        tty.ring("done")

    def ask_words(self, tty: Teletype, timeout: float) -> dict[str, str] | None:
        from ..wordfilter import from_settings
        word_filter = from_settings(self.config.get("telegram"))
        longest = int(self.settings.get("max_chars", 16))
        words: dict[str, str] = {}
        for blank, question, picks in QUESTIONS:
            for _ in range(3):
                answer = tty.read_line(question, timeout=timeout)
                if answer is None:
                    return None
                word = clean_word(answer, tty.charset, longest)
                if word and word_filter and word_filter.check(word):
                    tty.line("LET'S KEEP IT FIT TO PRINT. ANOTHER, PLEASE.")
                    continue
                break
            else:
                word = ""
            if not word:
                word = random.choice(picks)
                tty.line(f"THE EDITOR PICKS: {word}")
            words[blank] = word
        return words


def clean_word(text: str, charset, longest: int) -> str:
    """Letters, figures and a little punctuation, as the page can print them."""
    kept = re.sub(r"[^A-Z0-9 .'-]", "", sanitize(text.upper(), charset))
    return " ".join(kept.split())[:longest].strip()
