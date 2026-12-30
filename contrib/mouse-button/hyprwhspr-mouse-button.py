#!/usr/bin/env python3
"""Toggle hyprwhspr recording with one mouse button, except while given games run.

GNOME shortcuts cannot hold mouse buttons, so this reads the mouse's evdev node.
The device is not grabbed. With --exclusive the button alone is remapped in the
kernel, while no such game runs, to a key code the desktop did not see on this mouse
when it opened it and therefore drops. Pointer motion never passes through here.
"""

import argparse
import fcntl
import os
import select
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

EV_SYN, EV_KEY, EV_MAX = 0x00, 0x01, 0x1f
BUTTONS = {'middle': 0x112, 'back': 0x113, 'forward': 0x114}
BTN_LEFT, KEY_F24 = 0x110, 194
EVENT = struct.Struct('llHHi')
EVIOCSMASK = 0x40104593
EVIOCGID = 0x80084502
EVIOCGKEYCODE, EVIOCSKEYCODE = 0x80084504, 0x40084504
HID_BUTTON_PAGE = 0x90000
CHECK_SECONDS = 3  # how soon a started game or a reconnected mouse is noticed
RESCAN_SECONDS = 30  # device scan while a mouse is already open
DEBOUNCE_SECONDS = 0.3
COMMAND_SECONDS = 15


def find_nodes(vendor, product, codes, sysfs=Path('/sys/class/input')):
    """Event nodes of the given USB device that have a left button and any of the codes."""
    nodes = set()
    for entry in sysfs.glob('event*'):
        device = entry / 'device'
        try:
            ids = [(device / 'id' / name).read_text().strip() for name in ('vendor', 'product')]
            words = (device / 'capabilities' / 'key').read_text().split()
        except OSError:
            continue  # unplugged during the scan
        keys = sum(int(word, 16) << (64 * i) for i, word in enumerate(reversed(words)))
        if (ids == [vendor, product] and keys >> BTN_LEFT & 1
                and any(keys >> code & 1 for code in codes)):
            nodes.add(entry.name)
    return nodes


def running(names, proc='/proc'):
    # Plain system calls: this walks every process every few seconds.
    names = {os.fsencode(name) for name in names}
    for pid in os.listdir(proc) if names else ():
        if not pid.isdigit():
            continue
        try:
            fd = os.open(f'{proc}/{pid}/comm', os.O_RDONLY | os.O_CLOEXEC)
        except OSError:
            continue  # the process has exited
        try:
            if os.read(fd, 64).rstrip(b'\n') in names:
                return True
        except OSError:
            pass
        finally:
            os.close(fd)
    return False


def is_press(data, codes):
    """True when the raw evdev data contains a press (not a release) of any of the codes."""
    whole = len(data) - len(data) % EVENT.size
    return any(kind == EV_KEY and code in codes and value == 1
               for *_, kind, code, value in EVENT.iter_unpack(data[:whole]))


def open_node(name, vendor, product, codes):
    fd = os.open(f'/dev/input/{name}', os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        # The name may have passed to another device since the scan.
        ids = struct.unpack('4H', fcntl.ioctl(fd, EVIOCGID, bytes(8)))
        if ids[1:3] != (int(vendor, 16), int(product, 16)):
            raise OSError('another device took this node')
        # Have the kernel drop everything else, so motion never wakes this process.
        import ctypes
        for kind in range(EV_SYN + 1, EV_MAX):
            mask = bytearray(96)
            if kind == EV_KEY:
                for code in codes:
                    mask[code // 8] |= 1 << code % 8
            buffer = (ctypes.c_char * len(mask)).from_buffer(mask)
            fcntl.ioctl(fd, EVIOCSMASK, struct.pack('IIQ', kind, len(mask), ctypes.addressof(buffer)))
    except OSError:
        os.close(fd)
        raise
    return fd


def set_hidden(fd, button, hidden):
    """Remap the button to F24, or back. Raises OSError if the mouse cannot do it."""
    scancode = HID_BUTTON_PAGE + button - BTN_LEFT + 1
    current = struct.unpack('II', fcntl.ioctl(fd, EVIOCGKEYCODE, struct.pack('II', scancode, 0)))[1]
    if current not in (button, KEY_F24):
        raise OSError(f'unexpected key code {current:#x} for the button')
    wanted = KEY_F24 if hidden else button
    if current != wanted:
        fcntl.ioctl(fd, EVIOCSKEYCODE, struct.pack('II', scancode, wanted))
        print('Button hidden from applications' if hidden else 'Button restored', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', required=True, metavar='VENDOR:PRODUCT', help='USB id, e.g. 3554:f53e')
    parser.add_argument('--button', choices=BUTTONS, default='forward')
    parser.add_argument('--unless-running', action='append', default=[], metavar='PROCESS',
                        help='ignore the button while this process exists (repeatable)')
    parser.add_argument('--exclusive', action='store_true',
                        help='hide the button from applications unless such a process runs')
    parser.add_argument('command', nargs='+', help='command to run on press')
    args = parser.parse_args()
    vendor, product = args.device.lower().split(':')
    button = BUTTONS[args.button]

    games = set(args.unless_running)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    opened = {}
    try:
        listen(args, vendor, product, button, games, opened)
    finally:
        for fd in opened.values():
            try:
                set_hidden(fd, button, False)
            except OSError:
                pass  # unplugged; a reconnected mouse starts with the default mapping


def listen(args, vendor, product, button, games, opened):
    codes = (button, KEY_F24) if args.exclusive else (button,)
    failed, last_press, child, started = set(), float('-inf'), None, 0
    nodes, scanned = set(), float('-inf')
    poller = select.poll()

    def close(name):
        fd = opened.pop(name)
        poller.unregister(fd)
        os.close(fd)

    while True:
        if not opened or time.monotonic() - scanned > RESCAN_SECONDS:
            scanned = time.monotonic()
            nodes = find_nodes(vendor, product, codes)
            failed &= nodes
            for name in set(opened) - nodes:
                close(name)
        for name in sorted(nodes - set(opened)):
            try:
                opened[name] = open_node(name, vendor, product, codes)
            except OSError as exc:
                if name not in failed:
                    print(f'Cannot read {name}: {exc}', flush=True)
                    failed.add(name)
                continue
            failed.discard(name)
            poller.register(opened[name], select.POLLIN)
            print(f'Listening on {name}', flush=True)

        hidden = args.exclusive and not running(games)
        for name, fd in list(opened.items()):
            try:
                set_hidden(fd, button, hidden)
            except OSError as exc:
                if name not in failed:
                    print(f'Cannot remap the button on {name}: {exc}', flush=True)
                    failed.add(name)

        ready = {fd for fd, _ in poller.poll(CHECK_SECONDS * 1000)}
        pressed = False
        for name, fd in list(opened.items()):
            if fd not in ready:
                continue
            try:
                pressed |= is_press(os.read(fd, EVENT.size * 64), codes)
            except BlockingIOError:
                continue
            except OSError:
                close(name)  # the mouse went away; the next scan finds it again
        # The command runs on its own, so it never delays giving the button to a game.
        now = time.monotonic()
        if child and child.poll() is not None:
            print(f'Command exited with {child.returncode}', flush=True)
            child = None
        elif child and now - started > COMMAND_SECONDS:
            child.kill()
        if not pressed or now - last_press < DEBOUNCE_SECONDS:
            continue
        last_press = now
        if running(games):
            print('Ignored: game is running', flush=True)
        elif child:
            print('Ignored: the previous command is still running', flush=True)
        else:
            try:
                child, started = subprocess.Popen(args.command, stdout=subprocess.DEVNULL), now
                print('Button pressed', flush=True)
            except OSError as exc:
                print(f'Command failed: {exc}', flush=True)


if __name__ == '__main__':
    main()
