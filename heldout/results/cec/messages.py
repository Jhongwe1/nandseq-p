# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""CEC messages whose fields come from the payload, in the order in which they go on the wire.

From the HDMI Specification 1.3a, Supplement 1 (CEC): the addresses of Table 5, the messages of Tables 7
to 23 and the operands of Table 26. A value that the tables call reserved is not allowed.
"""
from dataclasses import dataclass


class Fields:
    """A field of n bits takes the next ceil(n / 8) bytes, big-endian, and keeps the lowest n bits. If the
    specification does not allow that value, it takes the next bytes."""

    def __init__(self, data):
        self.data = iter(data)

    def take(self, bits, allowed=None):
        while True:
            value = 0
            for _ in range(0, bits, 8):
                value = value << 8 | next(self.data)
            value &= (1 << bits) - 1
            if allowed is None or value in allowed:
                return value


# An operand is a function that draws it and returns its bytes. Where the length is open, EOM is drawn too:
# 1 says that the message ends here.

def number(size, allowed=None):
    return lambda f: list(f.take(8 * size, allowed).to_bytes(size, "big"))


def bcd(last):
    return number(1, [int(str(n), 16) for n in range(last + 1)])


def several(*operands):
    return lambda f: [byte for operand in operands for byte in operand(f)]


def optional(operand):
    return lambda f: [] if f.take(1) else operand(f)


def up_to(longest, character):
    def operand(f):
        out = character(f)
        while len(out) < longest and not f.take(1):
            out += character(f)
        return out
    return operand


# The bibliographic codes of ISO 639-2, without qaa to qtz (for local use), and zho, which CEC 13.6.2 adds
LANGUAGES = """
aar abk ace ach ada ady afa afh afr ain aka akk alb ale alg alt amh ang anp apa ara arc arg arm arn arp art arw asm
ast ath aus ava ave awa aym aze bad bai bak bal bam ban baq bas bat bej bel bem ben ber bho bih bik bin bis bla bnt
bos bra bre btk bua bug bul bur byn cad cai car cat cau ceb cel cha chb che chg chi chk chm chn cho chp chr chu chv
chy cmc cnr cop cor cos cpe cpf cpp cre crh crp csb cus cze dak dan dar day del den dgr din div doi dra dsb dua dum
dut dyu dzo efi egy eka elx eng enm epo est ewe ewo fan fao fat fij fil fin fiu fon fre frm fro frr frs fry ful fur
gaa gay gba gem geo ger gez gil gla gle glg glv gmh goh gon gor got grb grc gre grn gsw guj gwi hai hat hau haw heb
her hil him hin hit hmn hmo hrv hsb hun hup iba ibo ice ido iii ijo iku ile ilo ina inc ind ine inh ipk ira iro ita
jav jbo jpn jpr jrb kaa kab kac kal kam kan kar kas kau kaw kaz kbd kha khi khm kho kik kin kir kmb kok kom kon kor
kos kpe krc krl kro kru kua kum kur kut lad lah lam lao lat lav lez lim lin lit lol loz ltz lua lub lug lui lun luo
lus mac mad mag mah mai mak mal man mao map mar mas may mdf mdr men mga mic min mis mkh mlg mlt mnc mni mno moh mon
mos mul mun mus mwl mwr myn myv nah nai nap nau nav nbl nde ndo nds nep new nia nic niu nno nob nog non nor nqo nso
nub nwc nya nym nyn nyo nzi oci oji ori orm osa oss ota oto paa pag pal pam pan pap pau peo per phi phn pli pol pon
por pra pro pus que raj rap rar roa roh rom rum run rup rus sad sag sah sai sal sam san sas sat scn sco sel sem sga
sgn shn sid sin sio sit sla slo slv sma sme smi smj smn smo sms sna snd snk sog som son sot spa srd srn srp srr ssa
ssw suk sun sus sux swa swe syc syr tah tai tam tat tel tem ter tet tgk tgl tha tib tig tir tiv tkl tlh tli tmh tog
ton tpi tsi tsn tso tuk tum tup tur tut tvl twi tyv udm uga uig ukr umb und urd uzb vai ven vie vol vot wak wal war
was wel wen wln wol xal xho yao yap yid yor ypk zap zbl zen zgh zha znd zul zun zxx zza zho
""".split()
PHYSICAL_ADDRESS, VENDOR_ID, PLUG = number(2), number(3), number(1, range(1, 256))
CHARACTER = number(1, range(0x20, 0x7F))
DURATION = several(bcd(99), bcd(59))
TIMER = several(number(1, range(1, 32)), number(1, range(1, 13)),           # day, month
                bcd(23), bcd(59), DURATION, number(1, range(128)))          # start, duration, days of the week
ANALOGUE = several(number(1, range(3)), number(2, range(1, 0xFFFF)), number(1, [*range(9), 31]))
PLAY_MODE = number(1, [0x05, 0x06, 0x07, 0x09, 0x0A, 0x0B, 0x15, 0x16, 0x17, 0x19, 0x1A, 0x1B, 0x20, 0x24, 0x25])
ON_OFF, STATUS_REQUEST = number(1, range(2)), number(1, range(1, 4))
RECORD_STATUS = number(1, [*range(0x01, 0x08), *range(0x09, 0x0F), *range(0x10, 0x18), 0x1A, 0x1B, 0x1F])
BROADCAST_SYSTEMS = [0x08, 0x09, 0x0A, 0x10, 0x11, 0x12, 0x18, 0x19, 0x1A, 0x1B]        # ARIB, ATSC, DVB


def language(f):
    code = ""                                                 # letter by letter, each of them one that can follow
    while len(code) < 3:
        code += chr(f.take(8, {ord(known[len(code)]) for known in LANGUAGES if known.startswith(code)}))
    return [*code.encode()]


def channel(f):
    parts = f.take(6, (1, 2))
    major = f.take(10, range(1000) if parts == 2 else None)
    return [*(parts << 10 | major).to_bytes(2, "big"), *number(2)(f)]


def digital(f):
    by_channel, system = f.take(1), f.take(7, BROADCAST_SYSTEMS)
    if by_channel:
        service = channel(f) + [0, 0]
    else:
        service = number(4)(f) + ([0, 0] if 0x10 <= system <= 0x12 else number(2)(f))   # ATSC needs only 4 bytes
    return [by_channel << 7 | system, *service]


def record_source(f):
    source = f.take(8, range(1, 6))
    return [source, *{1: several(), 2: digital, 3: ANALOGUE, 4: PLUG, 5: PHYSICAL_ADDRESS}[source](f)]


def external_source(f):
    source = f.take(8, (4, 5))
    return [source, *(PLUG if source == 4 else PHYSICAL_ADDRESS)(f)]


def timer_status(f):
    overlap, media, programmed = f.take(1), f.take(2, range(3)), f.take(1)
    info = f.take(4, range(8, 12) if programmed else [*range(1, 11), 14])
    space_left = optional(DURATION) if info in ((9, 11) if programmed else (14,)) else several()
    return [overlap << 7 | media << 5 | programmed << 4 | info, *space_left(f)]


def tuner_status(f):
    recording, display = f.take(1), f.take(7, range(3))
    analogue = f.take(1) if display == 1 else display == 2
    return [recording << 7 | display, *(ANALOGUE if analogue else digital)(f)]


def audio_status(f):
    mute, volume = f.take(1), f.take(7, [*range(101), 127])
    return [mute << 7 | volume]


UI_COMMANDS = [*range(0x00, 0x0E), *range(0x20, 0x2D), *range(0x2F, 0x39), *range(0x40, 0x4F), *range(0x50, 0x56),
               *range(0x60, 0x6E), *range(0x71, 0x77)]


def ui_command(f):
    code = f.take(8, UI_COMMANDS)
    more = {0x60: PLAY_MODE, 0x67: channel, 0x68: number(1), 0x69: number(1), 0x6A: number(1)}.get(code)    # Table 6
    return [code, *(optional(more)(f) if more else [])]


def feature_opcode(f):
    return [f.take(8, {*DIRECTED, *BROADCAST})]


NOTHING = several()
DIRECTED = {
    0x00: several(feature_opcode, number(1, range(5))),       # Feature Abort
    0x04: NOTHING,                                            # Image View On
    0x05: NOTHING, 0x06: NOTHING,                             # Tuner Step Increment, Decrement
    0x07: tuner_status,                                       # Tuner Device Status
    0x08: STATUS_REQUEST,                                     # Give Tuner Device Status
    0x09: record_source,                                      # Record On
    0x0A: RECORD_STATUS,                                      # Record Status
    0x0B: NOTHING, 0x0D: NOTHING, 0x0F: NOTHING,              # Record Off, Text View On, Record TV Screen
    0x1A: STATUS_REQUEST,                                     # Give Deck Status
    0x1B: number(1, range(0x11, 0x20)),                       # Deck Status
    0x33: several(TIMER, ANALOGUE), 0x34: several(TIMER, ANALOGUE),                    # Clear, Set Analogue Timer
    0x35: timer_status,                                       # Timer Status
    0x36: NOTHING,                                            # Standby
    0x41: PLAY_MODE,                                          # Play
    0x42: number(1, range(1, 5)),                             # Deck Control
    0x43: number(1, (0x00, 0x01, 0x02, 0x80)),                # Timer Cleared Status
    0x44: ui_command, 0x45: NOTHING,                          # User Control Pressed, Released
    0x46: NOTHING, 0x47: up_to(14, CHARACTER),                # Give, Set OSD Name
    0x64: several(number(1, (0x00, 0x40, 0x80)), up_to(13, CHARACTER)),                # Set OSD String
    0x67: up_to(14, CHARACTER),                               # Set Timer Program Title
    0x70: optional(PHYSICAL_ADDRESS),                         # System Audio Mode Request
    0x71: NOTHING,                                            # Give Audio Status
    0x72: ON_OFF,                                             # Set System Audio Mode
    0x7A: audio_status,                                       # Report Audio Status
    0x7D: NOTHING, 0x7E: ON_OFF,                              # Give System Audio Mode Status, and the answer
    0x83: NOTHING,                                            # Give Physical Address
    0x89: up_to(14, number(1)),                               # Vendor Command
    0x8A: up_to(14, number(1)), 0x8B: NOTHING,                # Vendor Remote Button Down, Up
    0x8C: NOTHING,                                            # Give Device Vendor ID
    0x8D: number(1, range(3)), 0x8E: ON_OFF,                  # Menu Request, Status
    0x8F: NOTHING, 0x90: number(1, range(4)),                 # Give Device Power Status, and the answer
    0x91: NOTHING,                                            # Get Menu Language
    0x92: ANALOGUE, 0x93: digital,                            # Select Analogue, Digital Service
    0x97: several(TIMER, digital), 0x99: several(TIMER, digital),                      # Set, Clear Digital Timer
    0x9A: number(1, range(7)),                                # Set Audio Rate
    0x9D: PHYSICAL_ADDRESS,                                   # Inactive Source
    0x9E: number(1, range(5)), 0x9F: NOTHING,                 # CEC Version, Get CEC Version
    0xA0: several(VENDOR_ID, up_to(11, number(1))),           # Vendor Command With ID
    0xA1: several(TIMER, external_source), 0xA2: several(TIMER, external_source),      # Clear, Set External Timer
    0xFF: NOTHING,                                            # Abort
}
BROADCAST = {
    0x32: language,                                           # Set Menu Language
    0x36: NOTHING,                                            # Standby
    0x72: ON_OFF,                                             # Set System Audio Mode
    0x80: several(PHYSICAL_ADDRESS, PHYSICAL_ADDRESS),        # Routing Change
    0x81: PHYSICAL_ADDRESS,                                   # Routing Information
    0x82: PHYSICAL_ADDRESS,                                   # Active Source
    0x84: several(PHYSICAL_ADDRESS, number(1, (0, 1, 3, 4, 5))),                       # Report Physical Address
    0x85: NOTHING,                                            # Request Active Source
    0x86: PHYSICAL_ADDRESS,                                   # Set Stream Path
    0x87: VENDOR_ID,                                          # Device Vendor ID
    0x8A: up_to(14, number(1)), 0x8B: NOTHING,                # Vendor Remote Button Down, Up
    0xA0: several(VENDOR_ID, up_to(11, number(1))),           # Vendor Command With ID
}
ADDRESSES = [*range(12), 14, 15]                              # 12 and 13 are reserved
EVERYBODY = 15


@dataclass
class Message:
    blocks: list            # the information byte of each of the 1 to 16 blocks: header, opcode, operands
    refused: int = 16       # the number of the block that a follower refuses, if the message is that long

    @property
    def accepted(self):
        return self.refused >= len(self.blocks)

    @property
    def sent(self):
        """The blocks that get onto the wire: the initiator stops after the one that is refused."""
        return self.blocks[:self.refused + 1]


def message(f):
    initiator, destination = f.take(4, ADDRESSES), f.take(4, ADDRESSES)
    if destination == EVERYBODY:
        poll = False                                          # a header alone is a question to one device
    elif destination == initiator:
        poll = True                                           # and the only message to the own address (10.2.1)
    else:
        poll = f.take(1)                                      # EOM of the header
    refused = f.take(4)                                       # ACK is the followers': 7.2 lets them refuse any block
    blocks = [initiator << 4 | destination]
    if not poll:
        known = BROADCAST if destination == EVERYBODY else DIRECTED
        opcode = f.take(8, known)
        blocks += [opcode, *known[opcode](f)]
    return Message(blocks, refused)
