"""Name Home Assistant areas the way the Hub can show them."""

import unicodedata

from homeassistant.util import slugify

MAX_ROOMS = 8
NAME_BYTES = 47
# The letters of the Hub's fonts, tools/prepare_letter_font.py in the firmware.
LETTERS = (
    (0x20, 0x7E), (0xA1, 0xAC), (0xAE, 0x113), (0x116, 0x12B), (0x12E, 0x131), (0x134, 0x137), (0x139, 0x13E),
    (0x141, 0x148), (0x14A, 0x14D), (0x150, 0x17E), (0x218, 0x21B), (0x1E9E, 0x1E9E), (0x384, 0x38A),
    (0x38C, 0x38C), (0x38E, 0x3A1), (0x3A3, 0x3CE), (0x400, 0x45F), (0x490, 0x491), (0x4AE, 0x4AF),
    (0x4BA, 0x4BB), (0x4E8, 0x4E9), (0x2013, 0x2014), (0x2018, 0x201A), (0x201C, 0x2022), (0x2026, 0x2026),
)
# The first match wins, so "kids bedroom" is a children's room and "Waschküche"
# is not a kitchen. Three letters or fewer match a whole word only.
ICONS = (
    ("children_horse", "kid kids child nursery baby playroom teddy kinder enfant infant nino ninos cameretta "
                       "bambin dziec detsk детск"),
    ("wc", "wc toilet restroom powder туалет"),
    ("laundry", "laundry utility washing tumble waschk buanderie lavander lavadero wasruimte pralnia прачеч постироч"),
    ("kitchen", "kitchen kuche cuisine cocina cucina keuken kuchnia stove fridge countertop кухн"),
    ("dining", "dining silverware esszimmer manger comedor pranzo eetkamer jadalni столов"),
    ("living", "living lounge sofa wohnzimmer salon sejour estar soggiorno salotto woonkamer гостин"),
    ("bathroom", "bath shower badezimmer bad bain bano bagno banh badkamer lazienk ванн"),
    ("bedroom", "bedroom bed bunk schlafzimmer chambre dormitorio habitacion letto slaapkamer sypialn quarto спальн"),
    ("office", "office study desk arbeitszimmer buro bureau despacho oficina ufficio studio kantoor biuro gabinet "
               "кабинет офис"),
    ("garage", "garage garaz garaje carport гараж"),
    ("workshop", "workshop werkstatt atelier taller officina werkplaats warsztat hammer tools мастерск"),
    ("storage", "storage pantry attic loft closet wardrobe cellar basement keller abstell cave despensa trastero "
                "cantina ripostiglio berging zolder spizarni piwnic кладов подвал гардероб"),
    ("balcony", "balcon balkon terrac terras patio veranda loggia балкон террас"),
    ("garden", "garden garten jardin giardin tuin ogrod yard outside outdoor tree flower grass сад двор"),
    ("gym", "gym fitness dumbbell"),
    ("technical", "technical technik boiler server котельн серверн"),
    ("media", "media cinema theater theatre kino projector television tv"),
    ("hall", "hall corridor entrance entry stairs landing door flur diele entree couloir pasillo recibidor "
             "corridoio ingresso gang przedpok korytarz коридор прихож"),
)


def _drawn(ch):
    return any(first <= ord(ch) <= last for first, last in LETTERS)


def hub_name(name):
    """Return an area's name for the Hub, or nothing when no letter is left."""
    name = unicodedata.normalize("NFC", name)
    if any(ch.isalnum() and not _drawn(ch) for ch in name):
        name = slugify(name, separator=" ").capitalize()
    name = " ".join("".join(ch if _drawn(ch) else " " if ch.isspace() else "" for ch in name).split())
    return _cut(name, NAME_BYTES)


def _cut(name, size):
    return name.encode("utf-8")[:size].decode("utf-8", "ignore").strip()


def hub_names(areas):
    """Return the Hub's name for each area ID; a number tells equal ones apart."""
    names, taken = {}, set()
    # The oldest area keeps its name, so a new one can't take a room away from it.
    for area in sorted(areas, key=lambda area: area.created_at):
        name = short = hub_name(area.name)
        number = 1
        while name.casefold() in taken:
            number += 1
            name = f"{_cut(short, NAME_BYTES - len(str(number)) - 1)} {number}"
        if name:
            taken.add(name.casefold())
            names[area.id] = name
    return names


def _plain(text):
    text = unicodedata.normalize("NFD", text.casefold().replace("ł", "l"))
    return "".join(ch if ch.isalnum() else " " for ch in text if not unicodedata.combining(ch))


def room_icon(area):
    """Guess the Hub's icon from the area's own icon, then from its name."""
    for text in ((area.icon or "").rpartition(":")[2], area.name):
        text = _plain(text)
        words = text.split()
        for icon, stems in ICONS:
            if any(stem in words if len(stem) <= 3 else stem in text for stem in stems.split()):
                return icon
    return "other"


def alike(left, right):
    """Suggest the same room behind two names, such as Hall and Hallway."""
    left, right = sorted(("".join(_plain(name).split()) for name in (left, right)), key=len)
    return left == right or (len(left) > 2 and right.startswith(left) and right[len(left):].isalpha())
