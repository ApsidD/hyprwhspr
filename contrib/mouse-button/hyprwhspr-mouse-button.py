#!/usr/bin/env python3
"""Toggle hyprwhspr recording with one mouse button, except while given games run.

GNOME shortcuts cannot hold mouse buttons, so this reads the mouse's evdev node.
The device is not grabbed: applications keep receiving the button as usual.
"""

import argparse
import fcntl
import os
import select
import struct
import subprocess
import time
from pathlib import Path

EV_SYN, EV_KEY, EV_MAX = 0x00, 0x01, 0x1f
BUTTONS = {'middle': 0x112, 'back': 0x113, 'forward': 0x114}
EVENT = struct.Struct('llHHi')
EVIOCSMASK = 0x40104593
EVIOCGID = 0x80084502
RESCAN_SECONDS = 3  # the wireless mouse gets new nodes when it reconnects
DEBOUNCE_SECONDS = 0.3


def find_nodes(vendor, product, button, sysfs=Path('/sys/class/input')):
    """Event nodes of the given USB device that have the button."""
    nodes = set()
    for entry in sysfs.glob('event*'):
        device = entry / 'device'
        try:
            ids = [(device / 'id' / name).read_text().strip() for name in ('vendor', 'product')]
            words = (device / 'capabilities' / 'key').read_text().split()
        except OSError:
            continue  # unplugged during the scan
        keys = sum(int(word, 16) << (64 * i) for i, word in enumerate(reversed(words)))
        if ids == [vendor, product] and keys >> button & 1:
            nodes.add(entry.name)
    return nodes


def running(names, proc=Path('/proc')):
    for comm in proc.glob('[0-9]*/comm'):
        try:
            if os.fsdecode(comm.read_bytes()).strip() in names:
                return True
        except OSError:
            continue  # the process has exited
    return False


def is_press(data, button):
    """True when the raw evdev data contains a press (not a release) of the button."""
    whole = len(data) - len(data) % EVENT.size
    return any((kind, code, value) == (EV_KEY, button, 1)
               for *_, kind, code, value in EVENT.iter_unpack(data[:whole]))


def open_node(name, vendor, product, button):
    fd = os.open(f'/dev/input/{name}', os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        # The name may have passed to another device since the scan.
        ids = struct.unpack('4H', fcntl.ioctl(fd, EVIOCGID, bytes(8)))
        if ids[1:3] != (int(vendor, 16), int(product, 16)):
            raise OSError('another device took this node')
        # Have the kernel drop everything else, so motion never wakes this process.
        import ctypes
        for kind in range(EV_SYN + 1, EV_MAX):
            codes = bytearray(96)
            if kind == EV_KEY:
                codes[button // 8] = 1 << button % 8
            buffer = (ctypes.c_char * len(codes)).from_buffer(codes)
            fcntl.ioctl(fd, EVIOCSMASK, struct.pack('IIQ', kind, len(codes), ctypes.addressof(buffer)))
    except OSError:
        os.close(fd)
        raise
    return fd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', required=True, metavar='VENDOR:PRODUCT', help='USB id, e.g. 1532:0290')
    parser.add_argument('--button', choices=BUTTONS, default='forward')
    parser.add_argument('--unless-running', action='append', default=[], metavar='PROCESS',
                        help='ignore the button while this process exists (repeatable)')
    parser.add_argument('command', nargs='+', help='command to run on press')
    args = parser.parse_args()
    vendor, product = args.device.lower().split(':')
    button = BUTTONS[args.button]

    opened, failed, last_press = {}, set(), float('-inf')
    poller = select.poll()

    def close(name):
        fd = opened.pop(name)
        poller.unregister(fd)
        os.close(fd)

    while True:
        nodes = find_nodes(vendor, product, button)
        failed &= nodes
        for name in set(opened) - nodes:
            close(name)
        for name in sorted(nodes - set(opened)):
            try:
                opened[name] = open_node(name, vendor, product, button)
            except OSError as exc:
                if name not in failed:
                    print(f'Cannot read {name}: {exc}', flush=True)
                    failed.add(name)
                continue
            failed.discard(name)
            poller.register(opened[name], select.POLLIN)
            print(f'Listening on {name}', flush=True)

        ready = {fd for fd, _ in poller.poll(RESCAN_SECONDS * 1000)}
        pressed = False
        for name, fd in list(opened.items()):
            if fd not in ready:
                continue
            try:
                pressed |= is_press(os.read(fd, EVENT.size * 64), button)
            except BlockingIOError:
                continue
            except OSError:
                close(name)  # the mouse went away; the next scan finds it again
        now = time.monotonic()
        if not pressed or now - last_press < DEBOUNCE_SECONDS:
            continue
        last_press = now
        if running(set(args.unless_running)):
            print('Ignored: game is running', flush=True)
            continue
        try:
            result = subprocess.run(args.command, timeout=15, stdout=subprocess.DEVNULL)
            print(f'Button pressed, command exited with {result.returncode}', flush=True)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f'Command failed: {exc}', flush=True)


if __name__ == '__main__':
    main()
