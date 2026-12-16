#!/usr/bin/env python3
"""Rewrites DT_NEEDED / DT_RUNPATH strings of an ELF64 little-endian file in place.

Termux builds its packages for its own prefix: `proot` needs `libtalloc.so.2` and searches
`/data/data/com.termux/files/usr/lib`. An APK can only ship `lib*.so` files in its native
library directory, so the bundled copies are renamed (`libtalloc.so`) and the search path
becomes `$ORIGIN` (the directory of the binary itself, which bionic supports).

Each new string must not be longer than the old one; the rest of the old string is filled
with NUL bytes, so no other offset in the file moves.

usage: elf_relink.py FILE [--needed OLD=NEW ...] [--runpath NEW]
"""

import argparse
import struct
import sys

DT_NULL, DT_NEEDED, DT_STRTAB, DT_RPATH, DT_RUNPATH = 0, 1, 5, 15, 29
SHT_DYNAMIC = 6


def _dynamic(data):
    if data[:4] != b"\x7fELF" or data[4] != 2 or data[5] != 1:
        raise SystemExit("not a little-endian ELF64 file")
    shoff, = struct.unpack_from("<Q", data, 0x28)
    shentsize, shnum = struct.unpack_from("<HH", data, 0x3A)
    for i in range(shnum):
        base = shoff + i * shentsize
        sh_type, = struct.unpack_from("<I", data, base + 4)
        if sh_type != SHT_DYNAMIC:
            continue
        offset, size = struct.unpack_from("<QQ", data, base + 0x18)
        link, = struct.unpack_from("<I", data, base + 0x28)
        strtab = shoff + link * shentsize
        str_offset, = struct.unpack_from("<Q", data, strtab + 0x18)
        entries = []
        for pos in range(offset, offset + size, 16):
            tag, value = struct.unpack_from("<qQ", data, pos)
            if tag == DT_NULL:
                break
            entries.append((tag, value))
        return str_offset, entries
    raise SystemExit("no dynamic section")


def _string(data, at):
    end = data.index(b"\0", at)
    return data[at:end].decode()


def _replace(data, at, new):
    old = _string(data, at)
    encoded = new.encode()
    if len(encoded) > len(old):
        raise SystemExit(f"{new!r} is longer than {old!r}")
    data[at:at + len(old)] = encoded + b"\0" * (len(old) - len(encoded))
    return old


def relink(path, needed, runpath):
    data = bytearray(open(path, "rb").read())
    strtab, entries = _dynamic(data)
    for tag, value in entries:
        if tag not in (DT_NEEDED, DT_RUNPATH, DT_RPATH):
            continue
        at = strtab + value
        name = _string(data, at)
        if tag == DT_NEEDED and name in needed:
            _replace(data, at, needed[name])
        elif tag in (DT_RUNPATH, DT_RPATH) and runpath is not None:
            _replace(data, at, runpath)
    open(path, "wb").write(data)
    strtab, entries = _dynamic(data)
    return [(tag, _string(data, strtab + value)) for tag, value in entries
            if tag in (DT_NEEDED, DT_RUNPATH, DT_RPATH)]


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("file")
    parser.add_argument("--needed", action="append", default=[])
    parser.add_argument("--runpath")
    args = parser.parse_args(argv)
    needed = dict(item.split("=", 1) for item in args.needed)
    for tag, value in relink(args.file, needed, args.runpath):
        print(f"{args.file}: {'NEEDED' if tag == DT_NEEDED else 'RUNPATH'} {value}")


if __name__ == "__main__":
    main(sys.argv[1:])
