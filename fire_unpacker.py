#!/usr/bin/env python3
"""Unpack Pack-Fire (Axe of Delight) compressed Atari ST files.

Supports two on-disk layouts, auto-detected:

- v1.x: a self-packed executable. There is no text signature at the
  trailer; detection looks for the packer's own plaintext self-ID
  banner ("Pack-Fire by Axe/Delight") anywhere in the file. The file's
  last 12 bytes are [prime(4)][unpacked_size(4)][unused(4), observed
  all-zero], big-endian: `prime` seeds a 32-bit backward bit-reader
  (word-aligned vs not reload handling, matching the real 68k
  get_1_bit routine), `unpacked_size` is the original file's exact
  length.
- v2: a 12-byte header (uppercase "FIRE" signature, big-endian packed
  size including the header, big-endian unpacked size) at the front of
  the file, followed by the compressed bitstream, read with an 8-bit
  shift register instead of the v1.x 32-bit one.

**Only v1.x is verified.** It's been confirmed byte-for-byte against
an independently tool-unpacked reference (The Naughty Unpacker) of a
real packed executable, MULTIV15.PRG. The v2 path decodes without
error and produces output of the exact claimed length on every real
"FIRE"-headed sample file tried, but there is no known-good reference
to diff it against, so **treat v2 output as unverified** until one
turns up (the samples it was exercised against were later found to not
be confirmed genuine Atari ST Pack-Fire output in the first place).

The compressed bitstream is decoded *backwards* in both layouts, from
its own end toward the start. Output is built backwards too, letting
the depacker work in-place with no extra buffer -- a common trick in
Atari ST-scene crunchers of this era (the same trick Pack-Ice uses).

Each token is either a literal-copy run (bytes copied straight from the
tail of the compressed stream), a fixed-value literal byte (0x00, 0xFF,
or a power of two -- common immediate values, cheap to special-case), a
run of one repeated byte, or a back-reference match, chosen by a handful
of variable-length (unary/bit-prefixed) codes and two small lookup
tables -- identical between v1.x and v2 once the bits are extracted.

Cross-checked against the real Fire-Pack source ("Fire unpack-source,
(C) by Axe of Delight", both the v1.x 32-bit-register edition and the
v2 8-bit-register edition).
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

try:
    import PySimpleGUI as sg
    HAS_GUI = True
except ImportError:
    HAS_GUI = False


def _resource_path(name: str) -> Path:
    """Find a data file next to the script, or inside a PyInstaller bundle."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / name


FIRE_SIGNATURE_V2 = 0x46495245  # "FIRE"
FIRE_BANNER_V1 = b"Pack-Fire by Axe/Delight"


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def find_fire_signature(data: bytes) -> int:
    """Returns the byte offset of the v2 'FIRE' signature, or -1 if not found."""
    return data.find(struct.pack(">I", FIRE_SIGNATURE_V2))


def identify_fire(data: bytes) -> dict:
    """Detects either Fire-Pack generation. v1.x is checked first (it's
    the verified path): it has no signature at its trailer, so it's
    recognized by the packer's own plaintext self-ID banner
    ("Pack-Fire by Axe/Delight") appearing anywhere in the file; its
    last 12 bytes are then [prime(4)][unpacked_size(4)][unused(4),
    observed all-zero], big-endian -- `prime` seeds the 32-bit backward
    bit-reader starting right after it (offset = len(data)-12).

    Only if that's absent does this fall back to v2's explicit forward
    "FIRE" header -- checked second, and only accepted when its packed
    size exactly accounts for the rest of the file (an *unbounded*
    substring search for 4 arbitrary bytes anywhere in a binary
    otherwise risks a coincidental false match; this bit us for real
    when a v1.x executable's own compressed body happened to contain
    the same 4 bytes at a random offset with garbage size fields)."""
    if len(data) >= 12 and FIRE_BANNER_V1 in data:
        unpacked_size = struct.unpack_from(">I", data, len(data) - 8)[0]
        return {
            "version": 1,
            "offset": len(data) - 12,
            "packed_size": len(data),
            "unpacked_size": unpacked_size,
        }
    offset = find_fire_signature(data)
    if offset != -1:
        packed_size, unpacked_size = struct.unpack_from(">II", data, offset + 4)
        if offset + packed_size == len(data):
            return {
                "version": 2,
                "offset": offset,
                "packed_size": packed_size,
                "unpacked_size": unpacked_size,
            }
    raise ValueError("Not a Pack-Fire file ('FIRE' header / 'Pack-Fire' banner not found)")


# ---------------------------------------------------------------------------
# Decompressor (direct port of Axe of Delight's Fire-Pack algorithm)
# ---------------------------------------------------------------------------

# offset_table: (bits, base) pairs used for both short- and long-form
# back-reference offsets, and reused for the run-length repeat count.
# (Values are actual bit counts -- one more than the "bits-1" form the
# 68k source stores, since it feeds a dbf loop.)
_OFFSET_BITS = (0x4, 0x8, 0xC, 0x10)
_OFFSET_ADD = (0x0, 0x10, 0x110, 0x1110)

# more_table: (bits, base) pairs used for the classic-LZ string length.
_LENGTH_BITS = (4, 6, 8)
_LENGTH_ADD = (5, 16 + 5, 64 + 16 + 5)

# literal-run length: 4-tier escalating unary-ish prefix code.
_LIT_BITCOUNTS = (2, 2, 3, 10)
_LIT_TOTALS = (3, 3, 7, 0x3FF)
_LIT_COPYCOUNTS = (1, 4, 7, 0xE)


class _BitState:
    """8-bit-register bit reader for Fire-Pack v2 (unverified -- see
    module docstring)."""
    __slots__ = ("data", "src", "srcbase", "cmd")

    def __init__(self, data: bytes, srcbase: int):
        self.data = data
        self.srcbase = srcbase
        self.src = srcbase - 1
        self.cmd = data[self.src]

    def get_bit(self) -> int:
        if self.src == self.srcbase:
            return 0
        carry = 1 if (self.cmd & 0x80) else 0
        self.cmd = (self.cmd << 1) & 0xFF
        if self.cmd != 0:
            return carry
        self.src -= 1
        self.cmd = self.data[self.src]
        new_carry = 1 if (self.cmd & 0x80) else 0
        self.cmd = ((self.cmd << 1) & 0xFF) | carry
        return new_carry

    def get_bits(self, count: int) -> int:
        acc = 0
        for _ in range(count):
            acc = (acc << 1) | self.get_bit()
        return acc


class _BitStateV1:
    """32-bit-register bit reader for Fire-Pack v1.x, matching the real
    68k get_1_bit routine exactly: shift/test d7, and on exhaustion
    reload a fresh 32-bit big-endian word -- word-aligned addresses use
    a direct move.l, odd addresses use a 5-byte-shifted read instead
    (the 68k can't move.l from an odd address). Both paths prime a
    sentinel low bit so a a later shift-to-zero is unambiguous."""
    __slots__ = ("data", "a5", "d7", "carry", "extend")

    def __init__(self, data: bytes, a5: int, d7: int):
        self.data = data
        self.a5 = a5
        self.d7 = d7 & 0xFFFFFFFF
        self.carry = 0
        self.extend = 0

    def get_bit(self) -> int:
        old = self.d7
        overflow = (old & 0x80000000) != 0
        result = (old + old) & 0xFFFFFFFF
        self.d7 = result
        self.carry = 1 if overflow else 0
        self.extend = self.carry
        if result != 0:
            return self.carry
        if self.a5 & 1 == 0:
            self.a5 -= 4
            fresh = struct.unpack_from(">I", self.data, self.a5)[0]
            s = fresh + fresh + self.extend
            self.d7 = s & 0xFFFFFFFF
            self.carry = 1 if s >= (1 << 32) else 0
            self.extend = self.carry
            return self.carry
        else:
            fresh = struct.unpack_from(">I", self.data, self.a5 - 5)[0]
            v = (fresh << 8) & 0xFFFFFFFF
            v = (v & 0xFFFFFF00) | self.data[self.a5 - 1]
            self.a5 -= 4
            overflow2 = (v & 0x80000000) != 0
            self.d7 = ((v + v) & 0xFFFFFFFF) | 1
            self.carry = 1 if overflow2 else 0
            return self.carry

    def get_bits(self, count: int) -> int:
        acc = 0
        for _ in range(count):
            acc = (acc << 1) | self.get_bit()
        return acc


def _decompress_v1(data: bytes, a5_start: int, unpacked_len: int, prime: int) -> bytes:
    st = _BitStateV1(data, a5_start, prime)
    out = bytearray(unpacked_len)
    dst = unpacked_len

    def finished() -> bool:
        return dst == 0

    def output(val: int):
        nonlocal dst
        if dst != 0:
            dst -= 1
            out[dst] = val & 0xFF

    def copy_string(offset: int, count: int):
        nonlocal dst
        pcopy = dst + offset + count
        for _ in range(count):
            pcopy -= 1
            src_val = out[pcopy] if 0 <= pcopy < unpacked_len else 0
            output(src_val)

    def get_short_offset():
        acc = st.get_bits(2)
        if acc == 0:
            return False, 0
        acc -= 1
        bits = _OFFSET_BITS[acc]
        return True, _OFFSET_ADD[acc] + st.get_bits(bits)

    def get_long_offset():
        acc = st.get_bits(2)
        bits = _OFFSET_BITS[acc]
        return _OFFSET_ADD[acc] + st.get_bits(bits)

    while not finished():
        if st.get_bit() == 1:
            copycount = 0
            if st.get_bit() == 1:
                for i in range(4):
                    acc = st.get_bits(_LIT_BITCOUNTS[i])
                    if acc != _LIT_TOTALS[i]:
                        copycount = _LIT_COPYCOUNTS[i] + acc
                        break
            copycount += 1
            while copycount:
                copycount -= 1
                st.a5 -= 1
                if st.a5 < 0:
                    raise ValueError("Decompression ran past the start of the "
                                      "packed data -- file may be corrupt")
                output(data[st.a5])

        if finished():
            break

        cmd = st.get_bits(2)
        if cmd == 0:
            offset1 = st.get_bits(2)
            if offset1 == 0:
                run = get_long_offset()
                if run == 0:
                    continue
                tocopy = out[dst] if dst < unpacked_len else 0
                run += 1
                while run:
                    run -= 1
                    output(tocopy)
            else:
                offset1 -= 1
                base = st.get_bits(_LENGTH_BITS[offset1])
                length = base + _LENGTH_ADD[offset1]
                offset = get_long_offset()
                copy_string(offset, length)
        elif cmd == 1:
            offset = st.get_bits(8)
            copy_string(offset, 2)
        elif cmd == 2:
            found, offset = get_short_offset()
            if not found:
                output(0)
            else:
                copy_string(offset, 3)
        else:
            if st.get_bit() == 0:
                shift = st.get_bits(3)
                output(1 << shift)
            elif st.get_bit() == 0:
                found, offset = get_short_offset()
                if not found:
                    output(out[dst] if dst < unpacked_len else 0)
                else:
                    copy_string(offset, 4)
            else:
                found, offset = get_short_offset()
                if not found:
                    output(0xFF)
                else:
                    copy_string(offset, 5)

    return bytes(out)


def _get_short_offset(st: _BitState):
    """Returns (found, value). found=False means the 2-bit prefix was 0
    (a sentinel the caller special-cases, e.g. a fixed literal byte)."""
    acc = st.get_bits(2)
    if acc == 0:
        return False, 0
    acc -= 1
    bits = _OFFSET_BITS[acc]
    return True, _OFFSET_ADD[acc] + st.get_bits(bits)


def _get_long_offset(st: _BitState) -> int:
    acc = st.get_bits(2)
    bits = _OFFSET_BITS[acc]
    return _OFFSET_ADD[acc] + st.get_bits(bits)


def _decompress(data: bytes, srcbase: int, unpacked_len: int) -> bytes:
    """v2 decompressor (unverified -- see module docstring)."""
    st = _BitState(data, srcbase)
    out = bytearray(unpacked_len)
    dst = unpacked_len  # one greater than the next byte to write

    def finished() -> bool:
        return dst == 0

    def output(val: int):
        nonlocal dst
        if dst != 0:
            dst -= 1
            out[dst] = val & 0xFF

    def copy_string(offset: int, count: int):
        nonlocal dst
        pcopy = dst + offset + count
        for _ in range(count):
            pcopy -= 1
            src_val = out[pcopy] if 0 <= pcopy < unpacked_len else 0
            output(src_val)

    while not finished():
        # --- literal run, if the next bit says there is one ---
        if st.get_bit() == 1:
            copycount = 0
            if st.get_bit() == 1:
                for i in range(4):
                    acc = st.get_bits(_LIT_BITCOUNTS[i])
                    if acc != _LIT_TOTALS[i]:
                        copycount = _LIT_COPYCOUNTS[i] + acc
                        break
            copycount += 1
            while copycount:
                copycount -= 1
                st.src -= 1
                if st.src < 0:
                    raise ValueError("Decompression ran past the start of the "
                                      "packed data -- file may be corrupt")
                output(data[st.src])

        if finished():
            break

        # --- back-reference / special-byte dispatch ---
        cmd = st.get_bits(2)
        if cmd == 0:
            offset1 = st.get_bits(2)
            if offset1 == 0:
                run = _get_long_offset(st)
                if run == 0:
                    continue
                tocopy = out[dst] if dst < unpacked_len else 0
                run += 1
                while run:
                    run -= 1
                    output(tocopy)
            else:
                offset1 -= 1
                base = st.get_bits(_LENGTH_BITS[offset1])
                length = base + _LENGTH_ADD[offset1]
                offset = _get_long_offset(st)
                copy_string(offset, length)
        elif cmd == 1:
            offset = st.get_bits(8)
            copy_string(offset, 2)
        elif cmd == 2:
            found, offset = _get_short_offset(st)
            if not found:
                output(0)
            else:
                copy_string(offset, 3)
        else:
            if st.get_bit() == 0:
                shift = st.get_bits(3)
                output(1 << shift)
            elif st.get_bit() == 0:
                found, offset = _get_short_offset(st)
                if not found:
                    output(out[dst] if dst < unpacked_len else 0)
                else:
                    copy_string(offset, 4)
            else:
                found, offset = _get_short_offset(st)
                if not found:
                    output(0xFF)
                else:
                    copy_string(offset, 5)

    return bytes(out)


# ---------------------------------------------------------------------------
# Main unpack logic
# ---------------------------------------------------------------------------

def unpack_fire(data: bytes) -> bytes:
    """Decompress a Pack-Fire-compressed data blob (which may be embedded
    inside a larger file -- only the bytes from the 'FIRE'/banner
    onward are used). Auto-detects v1.x vs v2 (see identify_fire).
    v2 output is unverified -- see module docstring.

    Returns the raw decompressed bytes.
    """
    info = identify_fire(data)
    unpacked_size = info["unpacked_size"]
    if info["version"] == 2:
        srcbase = info["offset"] + info["packed_size"]
        result = _decompress(data, srcbase, unpacked_size)
    else:
        # v1.x: 12-byte trailer = [prime(4)][unpacked_size(4)][unused(4)].
        # a5 (the backward bit-reader's start) resumes right after the
        # prime field, i.e. at the trailer's own offset.
        prime = struct.unpack_from(">I", data, info["offset"])[0]
        result = _decompress_v1(data, info["offset"], unpacked_size, prime)
    if len(result) != unpacked_size:
        raise ValueError(f"Expected {unpacked_size} bytes, got {len(result)}")
    return result


def unpack_file(src: Path, dest: Path) -> tuple[int, int, dict]:
    packed = src.read_bytes()
    info = identify_fire(packed)
    result = unpack_fire(packed)
    dest.write_bytes(result)
    return len(packed), len(result), info


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def run_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Unpack Pack-Fire (Axe of Delight) compressed Atari ST files"
    )
    parser.add_argument("input", type=Path, nargs="?",
                        help="Packed .prg / .tos / .ttp / data file")
    parser.add_argument("-o", "--output", type=Path,
                        help="Output file (default: <name>_unpacked.prg)")
    parser.add_argument("--identify", action="store_true",
                        help="Show Fire header info and exit")
    args = parser.parse_args(argv)

    if not args.input:
        parser.print_help()
        return 1

    packed = args.input.read_bytes()

    if args.identify:
        info = identify_fire(packed)
        sig = "FIRE" if info["version"] == 2 else "Fire"
        print(f"{sig} (v{info['version']}) signature at : offset {info['offset']}")
        print(f"Packed size        : {info['packed_size']:,} bytes")
        print(f"Unpacked size      : {info['unpacked_size']:,} bytes")
        print(f"Packed file size   : {len(packed):,} bytes")
        if info["version"] == 2:
            print("NOTE: v2 decoding is unverified -- no known-good reference yet.")
        return 0

    output = args.output or args.input.with_name(args.input.stem + "_unpacked.prg")
    src_size, dest_size, info = unpack_file(args.input, output)
    print(f"Unpacked    : {output} ({dest_size:,} bytes)")
    print(f"From        : {args.input} ({src_size:,} bytes packed, "
          f"{info['packed_size']:,} bytes compressed span)")
    if info["version"] == 2:
        print("NOTE: v2 decoding is unverified -- no known-good reference yet.")
    return 0


# ---------------------------------------------------------------------------
# GUI
# ---------------------------------------------------------------------------

# Same structure/brightness as Ice Unpacker's own theme, hue-shifted
# toward a warm fire-red -- a distinct identity, not a recolor of the
# same accent.
FIRE_THEME = {
    "BACKGROUND": "#26201E",       # dark charcoal-red window background
    "TEXT": "#EDE8E6",             # near-white body text
    "INPUT": "#FFFFFF",            # white input fields
    "TEXT_INPUT": "#301C1A",       # dark text inside input fields
    "SCROLL": "#26201E",
    "BUTTON": ("#FFFFFF", "#8A3B33"),  # white text on muted fire-red
    "PROGRESS": ("#000000", "#000000"),
    "BORDER": 1,
    "SLIDER_DEPTH": 0,
    "PROGRESS_DEPTH": 0,
}
ACCENT_COLOR = "#E86F4A"   # subtitle / accent flame-orange
MUTED_COLOR = "#A08A85"    # de-emphasized secondary text (credit line)
INFO_TEXT = "#E0673F"      # warm orange-red, for the stats line


def run_gui() -> None:
    if not HAS_GUI:
        raise SystemExit("PySimpleGUI not installed; use CLI mode.")

    sg.theme_add_new("FireDark", FIRE_THEME)
    sg.theme("FireDark")

    layout = [
        [sg.Text("Fire Unpacker", font=("Helvetica", 16, "bold"))],
        [sg.Text("Decompress Atari ST files packed with Pack-Fire (Axe of Delight)",
                 font=("Helvetica", 10), text_color=ACCENT_COLOR)],
        [sg.Text("")],  # Spacing
        [
            sg.Text("Source:", size=(8, 1)),
            sg.Input(key="-SRC-", enable_events=True, size=(45, 1),
                     disabled=True, use_readonly_for_disable=False),
            sg.FileBrowse(file_types=(("Atari executables", "*.prg;*.tos;*.ttp;*.*"),)),
        ],
        [sg.Text("", size=(8, 1)), sg.Text("-", key="-INFO-", size=(50, 1),
                                            font=("Helvetica", 9), text_color=INFO_TEXT)],
        [
            sg.Text("Output:", size=(8, 1)),
            sg.Input(key="-DEST-", size=(45, 1)),
            sg.Button("Unpack", key="-UNPACK-", disabled=True),
        ],
        [sg.Text("", size=(8, 1)), sg.Text("-", key="-STATUS-", size=(60, 1),
                                            font=("Helvetica", 9), text_color=INFO_TEXT)],
        [sg.Text("")],  # Spacing
        [sg.Button("Exit"), sg.Push(), sg.Text("by Jeff Molofee (NeHe)", font=("Helvetica", 8), text_color=MUTED_COLOR)],
    ]
    icon_path = _resource_path("icon.ico")
    window = sg.Window(
        "Fire Unpacker", layout, finalize=True,
        icon=str(icon_path) if icon_path.exists() else None,
    )
    src_full_path = None
    dest_full_path = None

    while True:
        event, values = window.read()
        if event in (sg.WIN_CLOSED, "Exit"):
            break

        if event == "-SRC-" and values["-SRC-"]:
            src_full_path = Path(values["-SRC-"])
            try:
                info = identify_fire(src_full_path.read_bytes())
                dest_full_path = src_full_path.with_name(src_full_path.stem + "_unpacked.prg")
                window["-SRC-"].update(src_full_path.name)
                ver_note = "  (v2, UNVERIFIED)" if info["version"] == 2 else " (v1.x)"
                window["-INFO-"].update(
                    f"Fire{ver_note} @ {info['offset']}  |  {info['unpacked_size']:,} bytes unpacked"
                )
                window["-DEST-"].update(dest_full_path.name)
                window["-UNPACK-"].update(disabled=False)
                window["-STATUS-"].update("")
            except Exception as exc:
                window["-INFO-"].update(f"Not Fire-packed: {exc}")
                window["-DEST-"].update("")
                window["-UNPACK-"].update(disabled=True)

        if event == "-UNPACK-" and src_full_path:
            dest_name = values["-DEST-"].strip()
            if not dest_name:
                sg.popup_error("Output filename can't be empty.")
                continue
            dest_full_path = src_full_path.with_name(dest_name)
            try:
                _, dest_size, info = unpack_file(src_full_path, dest_full_path)
                window["-DEST-"].update(dest_full_path.name)
                window["-STATUS-"].update(
                    f"Done — {dest_size:,} bytes written to {dest_full_path.name}"
                )
            except Exception as exc:
                sg.popup_error(str(exc))

    window.close()


# ---------------------------------------------------------------------------

def _attach_console_if_cli() -> None:
    """On Windows, the compiled .exe is built windowed (no console of its
    own) so double-clicking it for GUI mode never flashes an extra window
    -- and, unlike a console-subsystem build, closing a console can't take
    the GUI down with it. But that means stdout/stderr start out unusable
    for CLI mode. When launched with args from an existing terminal, attach
    to *that* console instead of owning one, so output is actually visible.
    """
    if sys.platform != "win32" or len(sys.argv) <= 1:
        return
    try:
        import ctypes

        ATTACH_PARENT_PROCESS = -1
        if ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            sys.stdout = open("CONOUT$", "w")
            sys.stderr = open("CONOUT$", "w")
    except Exception:
        pass


def main() -> int:
    _attach_console_if_cli()
    if len(sys.argv) > 1:
        return run_cli()
    if HAS_GUI:
        run_gui()
        return 0
    print(
        "Usage: fire_unpacker.py packed.prg [-o out.prg] [--identify]",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
