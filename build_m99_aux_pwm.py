"""Build an 11-group M99 firmware with a temporary wheel/logo DPI overlay."""
from pathlib import Path
import hashlib
import json
import struct

from build_pwm_commit import ROOT

STOCK_SHA = 'b7a0cef66c8bf15b98ac3cd2f926bf51fbf700e8d0afc51c2b602010d0259339'
V2_SHA = '5834e60370d2453075ac0d857ec8fee84fec73901c0842c89b80e149b5b113a7'


def branch(address, call=False):
    return (0x2000 if call else 0x2800) | (address & 0x7ff) | ((address & 0x1800) << 3)


def build():
    stock = (ROOT/'application.bin').read_bytes()
    if hashlib.sha256(stock).hexdigest() != STOCK_SHA:
        raise ValueError('Unexpected stock application')
    words = list(struct.unpack('<7680H', stock))
    j = branch
    def c(address):return branch(address, True)
    def place(address, code, limit):
        assert address+len(code) <= limit and not any(words[address:address+len(code)])
        words[address:address+len(code)] = code
    write_address, resolve = 0x1c8c, 0x1cc3
    # Input E1 is LED index. Existing animation RGB slots still use 1C80.
    # Slots 9/10 use the two RGB triplets written by stock DPI handler 120E.
    resolver = [0x4761,0x0a09,0x3c0a,j(resolve+12),
                0x4761,0x0b80,0x0087,0x0f1c,0x0089,0x5d66,0x0708,j(resolve+13),
                0x0b9a,0x0083,0x0f04,0x0084,0x0003]
    place(resolve,resolver,0x1ce0)
    write = [0x4761,0x0a0b,0x3c0a,0x0003, 0x0f0d,0x40c0,c(resolve),
             # If overlay active, route only auxiliary writes to shadow bank 3.
             0x79c3,j(write_address+15),0x4761,0x0a09,0x380a,j(write_address+15),0x0f03,0x0084,
             0x4762,0x0082,0x0f08,0x0383,0x4763,0x0082,0x0f08,0x0383,0x4764,0x0082,0x0003]
    get = [0x4761,0x0a0b,0x3c0a,j(0x166e),c(resolve),
           0x0702,0x40e2,0x0f08,0x0383,0x0702,0x40e3,0x0f08,0x0383,0x0702,0x40e4,j(0x07e0)]
    place(write_address,write+get,0x1cc0)
    # Copy two PWM columns across three rows. Bank 3 9A..AB is the shadow;
    # bank 3 80..83 remains reserved for stock USB startup state.
    copy = 0x1906
    one = copy+14
    transfer = [0x0084,0x0f9a,0x0083,0x0f03,0x40d2,
                c(one),0x1483,c(one),0x0f07,0x0383,0x57d2,j(copy+5),0x0003,0x0000,
                0x0702,0x40d3,0x0f07,0x0484,0x4753,0x0082,0x0f07,0x0484,0x0003]
    place(copy,transfer,0x1920)
    start, finish = 0x1dea, 0x1df5
    overlay = [0x4740,0x0c0d,0x390a,j(0x1202),0x7dc3,j(0x1202),
               0x3410,0x0f04,c(copy),0x3010,j(0x1202),
               0x75c3,0x4740,0x0c0d,0x390a,j(0x11ef),
               0x3410,0x0f03,c(copy),0x3010,0x0003]
    place(start,overlay,0x1e00)
    assert words[0x00bc] == c(0x1202) and words[0x11ee] == 0x75c3
    words[0x00bc]=c(start)
    words[0x11ee]=j(finish)
    words[0x125f]=j(write_address)
    words[0x0812]=j(write_address+len(write))
    image=struct.pack('<7680H',*words)
    path=ROOT/'direct-pwm-logo-wheel.bin'
    path.write_bytes(image)
    meta={'stock_sha256':STOCK_SHA,'v2_sha256':V2_SHA,'sha256':hashlib.sha256(image).hexdigest(),
          'auxiliary_pwm_offsets':[[0x49a,0x4a2,0x4aa],[0x49b,0x4a3,0x4ab]],
          'page_words':[f'{i//2:04x}' for i in range(0,len(stock),64) if stock[i:i+64]!=image[i:i+64]]}
    path.with_suffix('.json').write_text(json.dumps(meta,indent=2)+'\n')
    print(meta)
    return image


if __name__=='__main__':build()
