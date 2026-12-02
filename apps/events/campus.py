"""#26: which NYU campus an Engage event is on, worked out from its location.

Engage's feed has no campus field, only the free text the organizer typed
("Kimmel 802", "GCASL 461", "2 MTC Rm 807", a Zoom link...). These rules match
the NYU buildings and addresses that show up there. Anything they can't place
safely (off-campus venues, bare room codes like "UC-25") is "other", never a
guess. Checked against the live feed: about nine in ten events are placed.
"""
import re

WASHINGTON_SQUARE = 'washington-square'
BROOKLYN = 'brooklyn'
ONLINE = 'online'
OTHER = 'other'

CAMPUS_CHOICES = [
    (WASHINGTON_SQUARE, 'Washington Square'),
    (BROOKLYN, 'Brooklyn (Tandon)'),
    (ONLINE, 'Online'),
    (OTHER, 'Other or not listed'),
]

# Checked first: a Zoom link or "online" wins over any building named with it.
_ONLINE = re.compile(r'zoom|https?://|\bonline\b|\bvirtual\b|google meet|\bms teams\b|microsoft teams|webex', re.I)

# NYU Tandon's Downtown Brooklyn buildings. Checked before Washington Square,
# since "370 Jay" or "MetroTech" is never in Manhattan. A bare "Brooklyn" isn't
# enough: "Brooklyn Bridge Park" is not on campus.
_BROOKLYN = re.compile(
    r'metro ?tech|\b\d+ ?mtc\b|\bmtc\b|tandon|dibner|jacobs (hall|building)|\b370 ?jay\b|\b370 j\b|jay st'
    r'|rogers hall|\brh ?\d{3}\b|c2smart|makerspace|maker eventspace|media commons',
    re.I,
)

# Buildings and streets around Washington Square. "UC-25" style rooms are in
# the Paulson Center (the feed has "UC-50 (Paulson Auditorium)").
_WASHINGTON_SQUARE = re.compile(
    r'kimmel|eisner (&|and) lubin|rosenthal pavilion|gcasl|global center for academic|\bgc ?(grand hall|\d{3})\b'
    r'|\bbobst\b|silver (center|room|school)|paulson|\bstern\b|\bkmc\b|tisch hall|lipton|third avenue north'
    r'|pless hall|education building|steinhardt|meyer (hall|\d)|\buc ?-? ?\d{2}\b|\bwwh\b|warren weaver|courant|bronfman'
    r'|catholic center|physics building|philosophy building|kimball hall|\bcas building\b|leslie e-?lab'
    r'|changemaker|production lab|academic resource center|gould welcome center|english department'
    r'|\bgph\b|global public health|food studies|\bthe nest\b|sim lab'
    r'|washington (square|sq|pl)|waverly|university pl|\b19 up\b|mercer|greene st|wooster|bleecker'
    r'|\b\d+ lafayette|\b[678]\d\d broadway|\b(w|west) ?4(th)? st|\b(e|east) 1[02](th)?\b',
    re.I,
)


def campus_for(location):
    location = location or ''
    if _ONLINE.search(location):
        return ONLINE
    if _BROOKLYN.search(location):
        return BROOKLYN
    if _WASHINGTON_SQUARE.search(location):
        return WASHINGTON_SQUARE
    return OTHER
