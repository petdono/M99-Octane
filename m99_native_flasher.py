"""Install or restore the MSI M99 firmware for the native OpenRGB plugin."""
import argparse
import json
import os
from pathlib import Path

from m99_flasher import run_flash
from m99_isp import PAGE_BYTES


VERSIONS = ('stock', 'direct-v2', 'direct-v3')
PATCH_WORDS = (0x00a0, 0x0800, 0x11e0, 0x1240, 0x1900, 0x1c80, 0x1ca0, 0x1cc0, 0x1de0)
ANCHOR_WORDS = (0x0000, 0x0900, 0x0960, 0x0fc0, 0x1200, 0x17e0)


def load_bundle():
    path = Path(__file__).with_name('m99-native-pages.json')
    bundle = json.loads(path.read_text(encoding='utf-8'))
    if bundle['schema'] != 1 or bundle['model'] != 'M99 HT68FB571 04D9:A09F firmware 3.01':
        raise ValueError('Unrecognized firmware bundle')
    pages = {int(word, 16): {version: bytes.fromhex(versions[version]) for version in VERSIONS}
             for word, versions in bundle['pages'].items()}
    anchors = {int(word, 16): bytes.fromhex(data) for word, data in bundle['anchors'].items()}
    if set(pages) != set(PATCH_WORDS) or set(anchors) != set(ANCHOR_WORDS):
        raise ValueError('Unexpected firmware page addresses')
    if any(len(page) != PAGE_BYTES for versions in pages.values() for page in versions.values()):
        raise ValueError('Invalid patch page length')
    if any(len(page) != PAGE_BYTES for page in anchors.values()):
        raise ValueError('Invalid identity page length')
    return pages, anchors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', nargs='?', choices=('install', 'check', 'restore-stock'))
    action = parser.parse_args().action
    interactive = action is None
    if interactive:
        print('MSI M99 Direct PWM firmware\n\n1. Install 11-group firmware\n2. Check firmware\n3. Restore stock\n')
        action = {'1': 'install', '2': 'check', '3': 'restore-stock'}.get(input('Choose an action: ').strip())
        if action is None:
            return 0
    log_dir = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'M99 Octane'
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        run_flash(action, log_dir / 'firmware-flash.jsonl', load_bundle(), ('stock', 'direct-v3'))
        return 0
    except (OSError, ValueError) as error:
        print(f'{error}\nLog: {log_dir / "firmware-flash.jsonl"}')
        return 1
    finally:
        if interactive:
            input('\nPress Enter to close.')


if __name__ == '__main__':
    raise SystemExit(main())
