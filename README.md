# Fire Unpacker for PC

![Fire Unpacker](app_image.jpg)

Unpacks Atari ST executables packed with Pack-Fire (Axe of Delight). Produces the same result as unpacking with Fire on a real ST — a standard, runnable TOS executable.

**Supported versions, auto-detected:**
- **v1.x** (self-packed-executable form, detected by the packer's own "Pack-Fire by Axe/Delight" plaintext banner) — **verified**, byte-for-byte, against an independent reference unpack (The Naughty Unpacker) of a real packed executable (MULTIV15.PRG). Trust this one.
- **v2** (front "FIRE" header layout) — **unverified**. It decodes without error and produces output of the exact claimed length on every real "FIRE"-headed sample tried, but there's no known-good reference to confirm the *content* is right, and the samples used to exercise it turned out not to be confirmed genuine Atari ST Pack-Fire output in the first place. Treat v2 output as a guess until a real reference turns up — the tool prints a warning whenever it's used.

## Requirements

- Python 3.10+
- Optional: PySimpleGUI (`pip install PySimpleGUI`) — enables GUI mode

## Usage

**Windows:** Double-click `start_app.bat` — it creates a local `.venv` and installs dependencies from `requirements.txt`, then launches the app. If `.venv` isn't set up yet, `start_app.bat` automatically triggers `install.bat` first; you can also run `install.bat` directly ahead of time if you just want dependencies installed without launching the app. Command-line arguments are passed through, e.g. `start_app.bat packed.prg --identify`.

**GUI:** run with no arguments. Source is Browse-only (pick a packed file; typing a path directly isn't allowed). Output defaults to `<name>_unpacked.prg` in the same folder as the source, and is freely editable before you click Unpack.

**Manual (any platform):**

```
python fire_unpacker.py packed.prg
python fire_unpacker.py packed.prg -o output.prg
python fire_unpacker.py packed.prg --identify
```

## Building from source

Run **`build.bat`** (double-click it, or run it from a command prompt in this folder). It needs Python 3.13 or newer on the PATH; it sets up a local `.venv`, installs the requirements and PyInstaller, and builds `dist\Fire Unpacker.exe`. The exe stays windowed when double-clicked, but attaches to your terminal and prints normally when run with command-line arguments from a shell.

Releases are made the same way: the GitHub **Release** workflow (`.github/workflows/release.yml`, run from the Actions tab with a version such as `v1.2.3`) runs `build.bat`, then publishes `Fire-Unpacker-vX.Y.Z-windows-x64.zip` holding the program, `README.md`, `LICENSE` and `app_image.jpg`.

## Examples

```
python fire_unpacker.py {filename}.prg
    -> writes {filename}_unpacked.prg

python fire_unpacker.py {filename}.prg --identify
    -> Fire (v1) signature at offset : xxx
       Packed size    : xxx bytes
       Unpacked size  : xxx,xxx bytes
       Packed file size : xxx bytes
```

## Supported Packers

- Pack-Fire v1.x (Axe of Delight) — self-packed executables, **verified**
- Pack-Fire v2 (Axe of Delight, "FIRE" header) — **unverified**, see above

**Not supported:** PFX/PFXPAK, Pack-Ice, Synergy, UPX, or other non-Fire packers.
**Not supported:** generic LHA archives (use lhasa for those).

## How It Works

1. Detects the format: the packer's own "Pack-Fire by Axe/Delight" plaintext banner anywhere in the file (v1.x, checked first since it's the verified path) or, failing that, a front "FIRE" header (v2), then reads the packed/unpacked size accordingly
2. Runs the reverse (end-to-start) LZ-style decompressor, reconstructing literal runs, fixed-value bytes, repeated-byte runs, and back-reference matches from a bit-reversed compressed stream
3. Writes the decompressed content — which is already a complete TOS file (header + text + data + relocation table) — directly to disk

## Notes

- Keep the original packed .prg to run on real hardware; some programs check their own filename or file size at startup.

## License

Licensed under the **GNU General Public License v3.0** (GPL-3.0). Free to use and change; if you share a modified version, you must share its source under the same license. See [LICENSE](LICENSE).

© 2026 Jeff Molofee

## Support

If you find this project useful, you can support my work on [Ko-fi](https://ko-fi.com/nehegl).

[![Support me on Ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/nehegl)
