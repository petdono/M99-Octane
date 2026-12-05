"""Build the offline HT68FB571 PWM commit routine for the recovered M99 map.

Caller supplies 27 staged duty bytes in bank 0 at MP0 and selects RAM bank 4
in MP1H. Clobbers A, MP0 and MP1L. Caller owns register/interrupt preservation
and must prevent the stock renderer overwriting the committed values.
"""
import hashlib
import json
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parent / 'analysis/firmware/mouse-readback'


def pwm_addresses():
    image = (ROOT / 'application.bin').read_bytes()
    mapping = json.loads((ROOT / 'pwm-map.json').read_text())
    if hashlib.sha256(image).hexdigest() != mapping['firmware_sha256']:
        raise ValueError('PWM map and stock image do not match')
    triplets = dict.fromkeys(tuple(int(a, 16) for a in s['pwm_addresses'])
                             for s in mapping['slots'])
    addresses = [a for triplet in triplets for a in triplet]
    if len(set(addresses)) != 27 or any(not 0x480 <= a <= 0x4ff for a in addresses):
        raise ValueError('Unexpected PWM layout')
    return addresses


def build_commit():
    words = []
    listing = ['; MP0 = bank 0 frame buffer, MP1H = 4']
    for address in pwm_addresses():
        offset = address & 255
        # MOV A,imm / MOV [MP1L],A / MOV A,[IAR0] / MOV [IAR1],A / INC [MP0].
        words.extend((0x0f00 | offset, 0x0083, 0x0700, 0x0082, 0x1481))
        listing.extend((f'    mov a, 0{offset:02x}h', '    mov [03h], a',
                        '    mov a, [00h]', '    mov [02h], a', '    inc [01h]'))
    words.append(3)
    listing.append('    ret')
    return struct.pack(f'<{len(words)}H', *words), '\n'.join(listing) + '\n'


def compact_commit(origin, table):
    """Build relocatable code and a separate ROM table for the same operation.

    MP0 points at bank 0 staging data and MP1H is 4. Clobbers A, status,
    MP0, MP1L, TBLP and TBHP. The caller must preserve them as needed.
    """
    offsets = [a & 255 for a in pwm_addresses()]
    size = len(offsets)
    if not 0 <= origin <= 0x1df2 or not 0 <= table <= 0x1e00-size:
        raise ValueError('Code or table would exceed the application')
    if table >> 8 != (table+size-1) >> 8:
        raise ValueError('Table crosses a ROM page')
    if origin < table+size and table < origin+14:
        raise ValueError('Code overlaps table')
    loop = origin+4
    jump = 0x2800 | (loop & 0x7ff) | ((loop & 0x1800) << 3)
    # Store the last pointer as an immediate, avoiding a separate RAM counter.
    words = [0x0f00 | (table >> 8), 0x0089, 0x0f00 | (table & 255), 0x0087,
             0x1d03, 0x0700, 0x0082, 0x1481, 0x1487,
             0x0f00 | ((table+size) & 255), 0x0407, 0x390a, jump, 0x0003]
    return tuple(words), tuple(offsets)


if __name__ == '__main__':
    binary, listing = build_commit()
    (ROOT / 'pwm-commit.standalone.bin').write_bytes(binary)
    (ROOT / 'pwm-commit.asm').write_text(listing, encoding='ascii')
    print(f'Built {len(binary)//2} words for 27 PWM writes. Offline routine only.')
