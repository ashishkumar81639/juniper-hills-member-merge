"""Business constants. Changing one: bump RULES_VERSION, then run `python -m app.rebuild`."""

RULES_VERSION = "2"

CONSENT = {"granted", "revoked", "unknown"}
ENROLLMENT = {"active", "pending", "disenrolled", "deceased"}
OUTCOMES = {"reached", "no_answer", "voicemail", "wrong_number"}
MEASURES = {"CBP", "EED", "BCS-E"}

# The vendor sends both names and ISO codes.
LANGUAGE_CODES = {"English": "en", "Spanish": "es", "Vietnamese": "vi"}

# Lower rank = call first. Unknown risk sorts after every known level.
RISK_RANK = {"Very High": 0, "High": 1, "Moderate": 2, "Low": 3}
UNKNOWN_RISK_RANK = 4

# Common English and Spanish short forms. Data, not logic: extend freely.
NICKNAMES = [
    {"abigail", "abby"}, {"alejandro", "alex"}, {"alexander", "alex"}, {"alexandra", "alex"},
    {"andrew", "andy", "drew"}, {"anthony", "tony"}, {"barbara", "barb"}, {"benjamin", "ben"},
    {"catherine", "katherine", "kathy", "cathy", "kate", "katie"}, {"charles", "charlie", "chuck"},
    {"christopher", "chris"}, {"christine", "christina", "chris", "tina"}, {"daniel", "dan", "danny"},
    {"david", "dave"}, {"deborah", "debra", "debbie"}, {"dolores", "lola"}, {"donald", "don"},
    {"dorothy", "dot", "dottie"}, {"edward", "ed", "eddie", "ted"}, {"eduardo", "lalo"},
    {"elizabeth", "liz", "beth", "betty", "eliza"}, {"enrique", "kike"}, {"francisco", "paco", "pancho"},
    {"frederick", "fred"}, {"gerald", "jerry"}, {"gregory", "greg"}, {"guadalupe", "lupe", "lupita"},
    {"guillermo", "memo"}, {"harold", "harry", "hal"}, {"henry", "hank", "harry"}, {"ignacio", "nacho"},
    {"isabel", "chabela"}, {"jacob", "jake"}, {"james", "jim", "jimmy", "jamie"},
    {"jennifer", "jen", "jenny"},
    {"jesus", "chuy"}, {"john", "jack", "johnny"}, {"jonathan", "jon"}, {"jose", "pepe"},
    {"joseph", "joe", "joey"}, {"joshua", "josh"}, {"kenneth", "ken", "kenny"}, {"kimberly", "kim"},
    {"lawrence", "larry"}, {"leonard", "leo", "lenny"}, {"luis", "lucho"}, {"manuel", "manny", "manolo"},
    {"margaret", "maggie", "meg", "peggy", "marge"}, {"maria", "mari"}, {"matthew", "matt"},
    {"mercedes", "meche"}, {"michael", "mike", "mikey"}, {"nancy", "nan"}, {"nicholas", "nick"},
    {"pamela", "pam"}, {"patricia", "pat", "patty", "tricia"}, {"patrick", "pat"}, {"peter", "pete"},
    {"philip", "phillip", "phil"}, {"raymond", "ray"}, {"rebecca", "becky"},
    {"richard", "rich", "rick", "dick"}, {"robert", "rob", "bob", "bobby"}, {"roberto", "beto"},
    {"ronald", "ron"}, {"rosario", "charo"}, {"samuel", "sam"}, {"samantha", "sam"}, {"sandra", "sandy"},
    {"stephen", "steven", "steve"}, {"susan", "sue", "susie"}, {"theodore", "ted", "theo"},
    {"theresa", "teresa", "terry", "tess"}, {"thomas", "tom", "tommy"}, {"timothy", "tim"},
    {"victoria", "vicky"}, {"vincent", "vince", "vinny"}, {"virginia", "ginny"},
    {"william", "bill", "will", "billy", "liam"},
]  # fmt: skip
