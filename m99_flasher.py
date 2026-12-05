"""Standalone Windows flasher for the MSI M99 Direct PWM firmware patch."""
import argparse
import json
import sys
from pathlib import Path
import time

import hid

from direct_pwm_test import read_group, write_frame
from m99_isp import APP_BASE, BOOT_PID, RUNTIME_PID, PATCH_PAGES, PAGE_BYTES, Loader, wait_device
from m99_protocol import Mouse
from m99_test import read_state


def load_bundle():
    obj = json.loads(Path(__file__).with_name('m99-firmware-pages.json').read_text(encoding='utf-8'))
    if obj['schema'] != 1 or obj['model'] != 'M99 HT68FB571 04D9:A09F firmware 3.01':
        raise ValueError('Unrecognized firmware bundle')
    pages = {int(row['word'], 16): {key: bytes.fromhex(row[key]) for key in ('stock', 'direct')}
             for row in obj['pages']}
    anchors = {int(row['word'], 16): bytes.fromhex(row['data']) for row in obj['anchors']}
    if set(pages) != PATCH_PAGES or len(obj['pages']) != len(pages):
        raise ValueError('Patch page list does not match this flasher')
    if not anchors or set(anchors) & PATCH_PAGES:
        raise ValueError('Invalid firmware identity checks')
    for word, data in [(w, x) for w, versions in pages.items() for x in versions.values()] + list(anchors.items()):
        if word % (PAGE_BYTES//2) or not 0 <= word < 0x2000-APP_BASE or len(data) != PAGE_BYTES:
            raise ValueError('Invalid page size or address')
    if any(variants['stock'] == variants['direct'] for variants in pages.values()):
        raise ValueError('Unexpected identical page variants')
    return pages, anchors


class JournalLoader(Loader):
    def note(self, event, **fields):
        self.journal.write(json.dumps(dict(event=event, **fields)) + '\n')
        self.journal.flush()
        if event == 'page_verified':
            print(f"Verified page {fields['word']}", flush=True)
        if event == 'rollback_started':
            print('Write failed. Restoring the original pages.', flush=True)


def enter():
    if hid.enumerate(0x04d9, BOOT_PID):
        raise OSError('A Holtek bootloader is already present. Reconnect the M99 before starting.')
    mouse = Mouse()
    try:
        mouse.authenticate()
        if mouse.send(0x80, read=True)[1:3] != bytes([3, 1]):
            raise OSError('This bundle supports M99 firmware 3.01 only')
        before = read_state(mouse)
        mouse.send(0x0f, [0xaa, 0x55, 0xcc, 0x33, 0xbb, 0x99])
        try:
            mouse.send(0x8f, read=True)
        except OSError:
            pass  # the runtime handle can disappear before status is read
    finally:
        mouse.close()
    ds = wait_device(BOOT_PID)
    if len(ds) != 1 or (ds[0]['usage_page'], ds[0]['usage']) != (0xff00, 0x20):
        raise OSError('Unexpected USB bootloader interface')
    dev = hid.device()
    dev.open_path(ds[0]['path'])
    return dev, before


def detect(loader, pages, anchors):
    print('Checking the connected firmware against the bundle.', flush=True)
    for word, data in anchors.items():
        if not loader.compare(word, data):
            raise OSError(f'Unsupported firmware. Identity check failed at {word:04x}.')
    matches = set(next(iter(pages.values())))
    for word, variants in pages.items():
        matches = {name for name in sorted(matches) if loader.compare(word, variants[name])}
        if not matches:
            raise OSError(f'Unsupported or mixed firmware at {word:04x}.')
    if len(matches) != 1:
        raise OSError('Ambiguous firmware compare result')
    source = matches.pop()
    word = min(pages)
    data = pages[word][source]
    wrong = bytes([data[0] ^ 1]) + data[1:]
    if loader.compare(word, wrong) or not loader.compare(word, data):
        raise OSError('Bootloader comparator failed its positive and negative checks')
    return source


def run_flash(action, log, bundle=None, variants=('stock', 'direct')):
    pages, anchors = load_bundle() if bundle is None else bundle
    with log.open('a', encoding='utf-8') as journal:
        dev, before = enter()
        loader = JournalLoader(dev, journal, pages)
        loader.note('begin', action=action, before=before)
        attempted = []
        can_exit = False
        try:
            identity = loader.status()
            if identity[:3] != bytes.fromhex('007064'):
                raise OSError('Unsupported bootloader version or status')
            can_exit = True
            loader.send((7,))
            source = detect(loader, pages, anchors)
            target = {'install': variants[1], 'restore-stock': variants[0]}.get(action, source)
            print(f'Current firmware: {source}. Target: {target}.', flush=True)
            loader.note('images_matched', source=source, target=target)
            if source != target:
                # Installs handler code before redirects, restores redirects first.
                order = sorted(pages, key=lambda w: w < 0x1c80, reverse=target == variants[0])
                for word in order:
                    if pages[word][source] == pages[word][target]:
                        continue
                    attempted.append(word)
                    loader.program(word, pages[word][target])
                for word, page_versions in pages.items():
                    if not loader.compare(word, page_versions[target]):
                        raise OSError(f'Final compare failed at {word:04x}')
                loader.note('target_verified', target=target, count=len(attempted))
        except BaseException as error:
            loader.note('operation_failed', detail=str(error))
            if attempted:
                can_exit = False
                loader.note('rollback_started', source=source)
                try:
                    for word in reversed(attempted):
                        original = pages[word][source]
                        if not loader.compare(word, original):
                            loader.program(word, original)
                    can_exit = True
                    loader.note('rollback_verified', source=source)
                except Exception as rollback_error:
                    loader.note('rollback_failed', detail=str(rollback_error))
                    raise OSError('Rollback failed. The mouse was left in USB bootloader mode.') from rollback_error
            raise
        finally:
            try:
                if can_exit:
                    loader.select(6)
                    time.sleep(.1)
                    try:
                        loader.send((8,))
                    except OSError:
                        pass  # the USB handle can disappear during the exit
                    wait_device(RUNTIME_PID)
            finally:
                dev.close()
        mouse = Mouse()
        try:
            mouse.authenticate()
            after = read_state(mouse)
            if after['firmware_bytes'] != [3, 1]:
                raise OSError('Unexpected version after returning to runtime')
            if target.startswith('direct'):
                read_group(mouse, 0)
            loader.note('runtime_verified', target=target, after=after)
        finally:
            mouse.close()
        print(f'M99 is running {target} firmware in normal mouse mode.', flush=True)


def test_direct():
    mouse = Mouse()
    try:
        mouse.authenticate()
        read_group(mouse, 0)
        frame = tuple((16 + slot*10, 100 - slot*8, 32 + slot*12) for slot in range(9))
        write_frame(mouse, frame)
        if tuple(read_group(mouse, slot) for slot in range(9)) != frame:
            raise OSError('Direct PWM readback mismatch')
        changed = list(frame)
        changed[4] = (0, 110, 0)
        write_frame(mouse, changed, frame)
        if [read_group(mouse, slot) for slot in range(9)] != changed:
            raise OSError('Independent group readback mismatch')
        print('Verified all nine PWM groups. Changing group 4 left the other eight intact.')
    finally:
        mouse.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = ('check', 'install', 'restore-stock', 'test', 'studio')
    parser.add_argument('action', nargs='?', choices=commands)
    parser.add_argument('--log', type=Path, default=Path.cwd()/'m99-flash-log.jsonl')
    args = parser.parse_args()
    interactive = args.action is None
    if interactive:
        print('M99 Direct PWM | MSI M99 HT68FB571, firmware 3.01')
        print('1. Check firmware\n2. Install Direct PWM\n3. Restore stock\n4. Test Direct PWM\n5. Open M99 Studio\nEnter. Exit')
        selection = input('Select an action: ').strip()
        if selection not in {'1','2','3','4','5'}:
            return 0
        args.action = commands[int(selection)-1]
    result = 0
    try:
        if args.action == 'studio':
            from tkinter import Tk
            from m99_ui import App
            root = Tk()
            App(root)
            root.mainloop()
        elif args.action == 'test':
            test_direct()
        else:
            run_flash(args.action, args.log)
    except (Exception, KeyboardInterrupt) as error:
        print(f'M99 utility: {error or "Interrupted"}', file=sys.stderr)
        print(f'Flash log: {args.log.resolve()}', file=sys.stderr)
        result = 1
    if interactive:
        input('Press Enter to close.')
    return result


if __name__ == '__main__':
    raise SystemExit(main())
