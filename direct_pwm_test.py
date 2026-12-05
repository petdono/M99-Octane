"""Print or verify a nine-group direct PWM test frame for the patched M99."""
import argparse
from m99_protocol import Mouse, decode, packet


def frame_packets(groups):
    if len(groups) != 9 or any(len(g) != 3 for g in groups):
        raise ValueError('Expected nine groups of three PWM duty bytes')
    return [packet(9, (i, *g)) for i, g in enumerate(groups)]


def read_group(mouse, slot):
    if not 0 <= slot < 9:
        raise ValueError('PWM group must be 0 through 8')
    reply = mouse.send(0x89, [slot], read=True)
    if reply[1] != slot or any(reply[5:]):
        raise OSError('Unexpected PWM readback')
    return tuple(reply[2:5])


def write_frame(mouse, groups, previous=None):
    frame_packets(groups)  # validate every group before sending any writes
    for slot, rgb in enumerate(groups):
        if previous is None or rgb != previous[slot]:
            mouse.send(0x09, [slot, *rgb], settle=.002)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('slot', type=int, choices=range(9))
    parser.add_argument('rgb', type=int, choices=range(256), nargs=3)
    parser.add_argument('--execute', action='store_true', help='Write the frame and compare all PWM groups')
    args = parser.parse_args()
    groups = [(0, 0, 0)] * 9
    groups[args.slot] = tuple(args.rgb)
    if args.execute:
        mouse = Mouse()
        try:
            mouse.authenticate()
            read_group(mouse, args.slot)
            write_frame(mouse, groups)
            observed = [read_group(mouse, slot) for slot in range(9)]
            if observed != groups:
                raise OSError(f'PWM readback mismatch: {observed}')
            print('Verified all nine PWM groups on the mouse.')
        finally:
            mouse.close()
    else:
        for tx in frame_packets(groups):
            print(tx.hex(), decode(tx[1:]).hex())
