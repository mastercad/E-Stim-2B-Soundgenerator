"""Validate patched graphics and 16 KiB ELF alignment in the Android package."""

import io
import struct
import sys
import tarfile
import zipfile


def check_page_alignment(elf, name):
    if not elf.startswith(b"\x7fELF\x02\x01"):
        raise SystemExit(f"{name}: expected a 64-bit little-endian ELF library")
    offset, = struct.unpack_from("<Q", elf, 32)
    entry_size, count = struct.unpack_from("<HH", elf, 54)
    for index in range(count):
        kind, _, file_offset, address, _, _, _, alignment = struct.unpack_from(
            "<IIQQQQQQ", elf, offset + index * entry_size
        )
        if kind == 1 and (alignment < 16384 or (address - file_offset) % 16384):
            raise SystemExit(f"{name}: LOAD segment lacks 16 KiB alignment (alignment {alignment:#x})")


def verify_graphics_module(apk_path, architectures):
    with zipfile.ZipFile(apk_path) as apk:
        for arch in architectures:
            archive = apk.read(f"lib/{arch}/libpybundle.so")
            check_alignment = arch in ("arm64-v8a", "x86_64")
            if check_alignment:
                for name in apk.namelist():
                    if (name.startswith(f"lib/{arch}/") and name.endswith(".so")
                            and name != f"lib/{arch}/libpybundle.so"):
                        check_page_alignment(apk.read(name), name)
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as bundle:
                marker = "_python_bundle/site-packages/kivy/.draw-without-gil"
                module = "_python_bundle/site-packages/kivy/graphics/vbo.so"
                paths = {member.name.removeprefix("./"): member for member in bundle.getmembers()}
                if marker not in paths or module not in paths:
                    raise SystemExit(f"{arch}: the packaged Kivy drawing patch is missing")
                with bundle.extractfile(paths[module]) as graphics:
                    contents = graphics.read()
                if b"PyEval_SaveThread\0" not in contents or b"PyEval_RestoreThread\0" not in contents:
                    raise SystemExit(f"{arch}: the graphics module does not release the GIL")
                if check_alignment:
                    for name, entry in paths.items():
                        if entry.isfile() and name.endswith(".so"):
                            with bundle.extractfile(entry) as library:
                                check_page_alignment(library.read(), f"{arch}/{name}")
                print(f"{arch}: verified patched Kivy graphics module in {apk_path}")
                if check_alignment:
                    print(f"{arch}: verified 16 KiB ELF alignment")


if __name__ == "__main__":
    verify_graphics_module(sys.argv[1], sys.argv[2:] or ("arm64-v8a", "armeabi-v7a"))
