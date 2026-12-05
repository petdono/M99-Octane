"""USB ISP transport for the M99 HT68FB571 application pages."""
import hashlib
import json
import struct
import time

import hid

APP_BASE = 0x200
PAGE_BYTES = 64
PAGE_WORDS = PAGE_BYTES // 2
PATCH_PAGES = {0x0800, 0x1240, 0x1c80, 0x1ca0}
BOOT_PID = 0x8022
RUNTIME_PID = 0xa09f


def wait_device(pid):
    for _ in range(80):
        devices = hid.enumerate(0x04d9, pid)
        if devices:
            return devices
        time.sleep(.1)
    raise OSError(f'USB PID {pid:04x} did not appear')


class Loader:
    def __init__(self, device, journal, allowed_pages=PATCH_PAGES):
        self.device = device
        self.journal = journal
        self.allowed_pages = frozenset(allowed_pages)

    def note(self, event, **fields):
        row = dict(event=event, **fields)
        self.journal.write(json.dumps(row) + '\n')
        self.journal.flush()
        print(row, flush=True)

    def send(self, body):
        report = bytes([0, *body]).ljust(9, b'\0')
        self.note('feature_out', report=report.hex())
        if self.device.send_feature_report(report) != 9:
            raise OSError('Short bootloader feature write')

    def status(self):
        ack = bytes(self.device.get_feature_report(0, 9))
        self.note('feature_in', report=ack.hex())
        if len(ack) != 9 or ack[3:7] != b'iap-':
            raise OSError('Unexpected bootloader reply')
        return ack

    def select(self, low):
        self.send((6, (self.status()[2] & 0xf0) | low, *b'iap-hw'))

    def range(self, opcode, word, size=PAGE_BYTES):
        return bytes([opcode]) + struct.pack('<HH', word, size) + bytes(3)

    def data(self, data):
        if len(data) != PAGE_BYTES:
            raise ValueError('Incorrect page size')
        self.note('output_page', sha256=hashlib.sha256(data).hexdigest())
        if self.device.write(b'\0' + data) != 65:
            raise OSError('Short bootloader page transfer')

    def page_status(self, word):
        expected = APP_BASE + word + PAGE_WORDS
        for _ in range(10):
            time.sleep(.03)
            ack = self.status()
            if int.from_bytes(ack[7:9], 'little') == expected:
                return not bool(ack[2] & 0x80)
        raise OSError(f'Bootloader did not consume the page at {word:04x}')

    def compare(self, word, data):
        self.send(self.range(2, word))
        ack = self.status()
        if int.from_bytes(ack[7:9], 'little') != APP_BASE + word:
            raise OSError('Comparison selected an unexpected address')
        self.data(data)
        return self.page_status(word)

    def program(self, word, data):
        if word % PAGE_WORDS or word not in self.allowed_pages or not 0 <= word < 0x2000-APP_BASE:
            raise ValueError('Page is outside this patch')
        # ISPDLL EraseByPage -> C760, relative word address, type 0.
        self.send((4, 1))
        self.send((1, word & 255, word >> 8, 0, 0))
        time.sleep(.05)
        self.send((4, 0))
        # ISPDLL PartialProgram -> C230, transmit the same page twice.
        ack = self.status()
        self.send((6, ack[2] & 0x7c, *b'iap-hw'))
        for _ in range(10):
            time.sleep(.02)
            now = self.status()[2]
            if not (now & 0x83) and (now ^ ack[2]) & 0x7c == 0:
                break
        else:
            raise OSError('Bootloader did not acknowledge programming mode')
        self.send((4, 1))
        try:
            for _ in range(2):
                self.send(self.range(3, word))
                self.data(data)
                time.sleep(.06)
            if not self.page_status(word):
                raise OSError(f'Bootloader flagged programming error at {word:04x}')
        finally:
            self.send((4, 0))
        if not self.compare(word, data):
            raise OSError(f'Post-write verification failed at {word:04x}')
        self.note('page_verified', word=f'{word:04x}')
