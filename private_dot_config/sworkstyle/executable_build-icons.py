#!/usr/bin/env python3
"""Build a full-color OpenType CBDT/CBLC icon font from ~/.config/sworkstyle/icons.toml.

Zero external font libraries required (stdlib + Pillow only).
Generates ~/.local/share/fonts/SworkstyleIcons.ttf, refreshes fontconfig,
updates the managed custom-icon block in ~/.config/sworkstyle/config.toml,
and optionally restarts Waybar so Pango picks up newly added glyphs.

Usage:
  ~/.config/sworkstyle/build-icons.py [--no-reload] [--output PATH]
"""

from __future__ import annotations

import argparse
import io
import math
import os
import re
import struct
import subprocess
import sys
import tomllib
from pathlib import Path
from PIL import Image, ImageDraw

HOME = Path.home()
SWORK_DIR = HOME / ".config" / "sworkstyle"
MANIFEST_PATH = SWORK_DIR / "icons.toml"
SWORK_CONFIG_PATH = SWORK_DIR / "config.toml"
DEFAULT_FONT_PATH = HOME / ".local" / "share" / "fonts" / "SworkstyleIcons.ttf"

FONT_FAMILY = "SworkstyleIcons"
BASE_CODEPOINT = 0xF600  # Unused BMP PUA block (zero overlap with Iosevka Nerd Font)

# Metrics tuned so icons match Iosevka Nerd Font Propo optical height & tight spacing.
UPEM = 2048
ASCENT = 1900
DESCENT = -500
PPEM = 114
STRIKE_SIZE = 128
HORI_ASCENDER = 104
HORI_DESCENDER = -24
ADVANCE_PX = 124
ADVANCE_UNITS = round(ADVANCE_PX * UPEM / PPEM)

BEGIN_MARKER = "# BEGIN CUSTOM ICONS (managed by ~/.config/sworkstyle/build-icons.py)"
END_MARKER = "# END CUSTOM ICONS"


def strip_edge_background(img: Image.Image, tolerance: int = 28) -> Image.Image:
    """Flood-fill uniform outer background (including white squircle badges) transparent."""
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)
    px = img.load()
    w, h = img.size

    # Sample an opaque pixel along the midpoints/corners of the cropped bbox.
    ref = None
    candidates = [
        (w // 2, min(4, h - 1)),
        (w // 2, max(0, h - 5)),
        (min(4, w - 1), h // 2),
        (max(0, w - 5), h // 2),
        (0, 0),
        (w - 1, 0),
    ]
    for cx, cy in candidates:
        r, g, b, a = px[cx, cy]
        if a > 200:
            ref = (r, g, b)
            break
    if ref is None:
        return img

    rr, rg, rb = ref
    visited = bytearray(w * h)
    stack: list[tuple[int, int]] = []
    for x in range(w):
        stack.append((x, 0))
        stack.append((x, h - 1))
    for y in range(h):
        stack.append((0, y))
        stack.append((w - 1, y))

    while stack:
        x, y = stack.pop()
        idx = y * w + x
        if visited[idx]:
            continue
        visited[idx] = 1
        r, g, b, a = px[x, y]
        dist = max(abs(r - rr), abs(g - rg), abs(b - rb))
        if a < 16 or dist <= tolerance:
            px[x, y] = (r, g, b, 0)
            if x > 0:
                stack.append((x - 1, y))
            if x + 1 < w:
                stack.append((x + 1, y))
            if y > 0:
                stack.append((x, y - 1))
            if y + 1 < h:
                stack.append((x, y + 1))
        elif dist <= tolerance + 28:
            new_a = int(a * (dist - tolerance) / 28)
            px[x, y] = (r, g, b, new_a)
    return img


def render_icon_png(
    image_path: Path,
    *,
    rounded_badge: bool = False,
    strip_bg: bool = False,
    padding: int = 2,
) -> bytes:
    img = Image.open(image_path).convert("RGBA")

    if strip_bg:
        img = strip_edge_background(img)

    if rounded_badge:
        # Fit opaque square icon cleanly and apply an antialiased rounded-square mask.
        inner = STRIKE_SIZE - 2 * padding
        # Render mask at 4x for crisp antialiasing.
        img = img.resize((inner, inner), Image.Resampling.LANCZOS)
        scale = 4
        mask_hi = Image.new("L", (inner * scale, inner * scale), 0)
        draw = ImageDraw.Draw(mask_hi)
        radius = int(inner * scale * 0.22)
        draw.rounded_rectangle(
            [0, 0, inner * scale - 1, inner * scale - 1],
            radius=radius,
            fill=255,
        )
        mask = mask_hi.resize((inner, inner), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (STRIKE_SIZE, STRIKE_SIZE), (0, 0, 0, 0))
        canvas.paste(img, (padding, padding), mask)
    else:
        # Trim empty transparent margins so the visible glyph fills the icon cleanly.
        bbox = img.getbbox()
        if bbox:
            img = img.crop(bbox)
        max_dim = STRIKE_SIZE - 2 * padding
        w, h = img.size
        ratio = min(max_dim / max(w, 1), max_dim / max(h, 1))
        nw = max(1, round(w * ratio))
        nh = max(1, round(h * ratio))
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (STRIKE_SIZE, STRIKE_SIZE), (0, 0, 0, 0))
        ox = (STRIKE_SIZE - nw) // 2
        oy = (STRIKE_SIZE - nh) // 2
        canvas.paste(img, (ox, oy), img)

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def table_checksum(data: bytes) -> int:
    padded = data + b"\x00" * ((4 - len(data) % 4) % 4)
    total = 0
    for i in range(0, len(padded), 4):
        total = (total + struct.unpack(">I", padded[i : i + 4])[0]) & 0xFFFFFFFF
    return total


def build_head() -> bytes:
    # 54 bytes; checkSumAdjustment at offset 8 gets patched after assembling sfnt.
    return struct.pack(
        ">IIIIHHqqhhhhHHhhh",
        0x00010000,  # majorVersion=1, minorVersion=0
        0x00010000,  # fontRevision=1.0
        0,           # checkSumAdjustment (patched later)
        0x5F0F3CF5,  # magicNumber
        0x000B,      # flags
        UPEM,        # unitsPerEm
        0,           # created
        0,           # modified
        0,           # xMin
        DESCENT,     # yMin
        ADVANCE_UNITS,  # xMax
        ASCENT,      # yMax
        0,           # macStyle
        8,           # lowestRecPPEM
        2,           # fontDirectionHint
        0,           # indexToLocFormat
        0,           # glyphDataFormat
    )


def build_hhea(num_glyphs: int) -> bytes:
    return struct.pack(
        ">IhhhHhhhhhhhhhhhH",
        0x00010000,     # version 1.0
        ASCENT,         # ascender
        DESCENT,        # descender
        0,              # lineGap
        ADVANCE_UNITS,  # advanceWidthMax
        0, 0,           # minLeftSideBearing, minRightSideBearing
        ADVANCE_UNITS,  # xMaxExtent
        1, 0, 0,        # caretSlopeRise, caretSlopeRun, caretOffset
        0, 0, 0, 0,     # reserved
        0,              # metricDataFormat
        num_glyphs,     # numberOfHMetrics
    )


def build_maxp(num_glyphs: int) -> bytes:
    # Version 0.5 (6 bytes) — valid for bitmap-only CBDT/CBLC OpenType fonts.
    return struct.pack(">IH", 0x00005000, num_glyphs)


def build_os2(first_cp: int, last_cp: int) -> bytes:
    # OS/2 version 4 (96 bytes)
    return struct.pack(
        ">HhHHH11h10s4I4s3H3h2H2I2h3H",
        4,              # version
        ADVANCE_UNITS,  # xAvgCharWidth
        400,            # usWeightClass (Regular)
        5,              # usWidthClass (Normal)
        0,              # fsType
        650, 600, 0, 140,   # ySubscript*
        650, 600, 0, 480,   # ySuperscript*
        102, 512,           # yStrikeoutSize, yStrikeoutPosition
        0,                  # sFamilyClass
        b"\x02\x00\x05\x00\x00\x00\x00\x00\x00\x00",  # panose
        0, 0, 0, 0,         # ulUnicodeRange1..4
        b"SWRK",            # achVendID
        0x0040,             # fsSelection (REGULAR)
        first_cp & 0xFFFF,  # usFirstCharIndex
        last_cp & 0xFFFF,   # usLastCharIndex
        ASCENT,             # sTypoAscender
        DESCENT,            # sTypoDescender
        0,                  # sTypoLineGap
        ASCENT,             # usWinAscent
        abs(DESCENT),       # usWinDescent
        1, 0,               # ulCodePageRange1, 2
        1024,               # sxHeight
        1400,               # sCapHeight
        0,                  # usDefaultChar
        32,                 # usBreakChar
        1,                  # usMaxContext
    )


def build_hmtx(num_icon_glyphs: int) -> bytes:
    # Glyph 0: .notdef (aw=0)
    # Glyph 1: U+0020 space (aw=800 -> ~6px at 16px, matching Iosevka Nerd Font Propo)
    # Glyph 2: zero-width formatting chars U+202C/U+202D (aw=0)
    # Glyphs 3..N+2: CBDT color icons
    out = bytearray()
    out.extend(struct.pack(">Hh", 0, 0))
    out.extend(struct.pack(">Hh", 800, 0))
    out.extend(struct.pack(">Hh", 0, 0))
    for _ in range(num_icon_glyphs):
        out.extend(struct.pack(">Hh", ADVANCE_UNITS, 0))
    return bytes(out)


def build_cmap(codepoints: list[tuple[int, int]]) -> bytes:
    # Format 4 (BMP) + Format 12 (full Unicode) pointing to glyph IDs.
    # codepoints is sorted list of (cp, glyph_id).
    # Build contiguous segments for format 4.
    segments: list[tuple[int, int, int]] = []  # (start, end, start_gid)
    for cp, gid in codepoints:
        if segments and cp == segments[-1][1] + 1 and gid == segments[-1][2] + (cp - segments[-1][0]):
            s, _, g = segments[-1]
            segments[-1] = (s, cp, g)
        else:
            segments.append((cp, cp, gid))
    # Required terminal segment 0xFFFF
    segments.append((0xFFFF, 0xFFFF, 0))

    seg_count = len(segments)
    seg_count_x2 = seg_count * 2
    search_range = 2 * (2 ** int(math.floor(math.log2(seg_count))))
    entry_selector = int(math.floor(math.log2(seg_count)))
    range_shift = seg_count_x2 - search_range

    end_codes = b"".join(struct.pack(">H", e) for _, e, _ in segments)
    start_codes = b"".join(struct.pack(">H", s) for s, _, _ in segments)
    id_deltas = b"".join(
        struct.pack(">h", ((g - s) & 0xFFFF) - 0x10000 if ((g - s) & 0xFFFF) >= 0x8000 else ((g - s) & 0xFFFF))
        if s != 0xFFFF
        else struct.pack(">h", 1)
        for s, _, g in segments
    )
    id_range_offsets = b"\x00\x00" * seg_count

    fmt4_body = (
        struct.pack(">HHHH", seg_count_x2, search_range, entry_selector, range_shift)
        + end_codes
        + b"\x00\x00"
        + start_codes
        + id_deltas
        + id_range_offsets
    )
    fmt4 = struct.pack(">HHH", 4, 6 + len(fmt4_body), 0) + fmt4_body

    # Format 12 (segmented coverage)
    groups = [seg for seg in segments if seg[0] != 0xFFFF]
    fmt12_groups = b"".join(struct.pack(">III", s, e, g) for s, e, g in groups)
    fmt12 = struct.pack(">HHIII", 12, 0, 16 + len(fmt12_groups), 0, len(groups)) + fmt12_groups

    # Header with 3 encoding records: (0,3)->fmt4, (3,1)->fmt4, (3,10)->fmt12
    header_size = 4 + 3 * 8
    off_fmt4 = header_size
    off_fmt12 = off_fmt4 + len(fmt4)
    header = (
        struct.pack(">HH", 0, 3)
        + struct.pack(">HHI", 0, 3, off_fmt4)
        + struct.pack(">HHI", 3, 1, off_fmt4)
        + struct.pack(">HHI", 3, 10, off_fmt12)
    )
    return header + fmt4 + fmt12


def build_name(family: str) -> bytes:
    entries = [
        (1, family),
        (2, "Regular"),
        (3, f"{family}-Regular"),
        (4, f"{family} Regular"),
        (5, "Version 1.0"),
        (6, f"{family}-Regular"),
    ]
    records = []
    strings = bytearray()

    # Platform 1 (Macintosh, Roman, English) + Platform 3 (Windows, BMP, en-US)
    for plat, enc, lang, codec in (
        (1, 0, 0, "ascii"),
        (3, 1, 0x0409, "utf-16-be"),
    ):
        for name_id, text in entries:
            encoded = text.encode(codec)
            off = len(strings)
            strings.extend(encoded)
            records.append((plat, enc, lang, name_id, len(encoded), off))

    records.sort()
    string_offset = 6 + len(records) * 12
    out = bytearray(struct.pack(">HHH", 0, len(records), string_offset))
    for rec in records:
        out.extend(struct.pack(">HHHHHH", *rec))
    out.extend(strings)
    return bytes(out)


def build_post() -> bytes:
    # Version 3.0 (32 bytes, no glyph name strings required)
    return struct.pack(">Iihh5I", 0x00030000, 0, -100, 50, 0, 0, 0, 0, 0)


def build_cbdt_cblc(png_glyphs: list[bytes], first_gid: int = 3) -> tuple[bytes, bytes]:
    """Pack glyph IDs first_gid..last_gid into OpenType CBDT v3.0 (fmt 17) & CBLC v3.0 (fmt 1)."""
    last_gid = first_gid + len(png_glyphs) - 1

    # CBDT: 4-byte version header (0x00030000), followed by format-17 glyph records.
    cbdt = bytearray(struct.pack(">I", 0x00030000))
    image_data_offset = len(cbdt)  # 4
    rel_offsets: list[int] = []

    for png in png_glyphs:
        rel_offsets.append(len(cbdt) - image_data_offset)
        # Format 17: SmallGlyphMetrics (5 bytes: height, width, bearingX, bearingY, advance) + uint32 dataLen + PNG
        cbdt.extend(
            struct.pack(
                ">BBbbBI",
                STRIKE_SIZE,
                STRIKE_SIZE,
                0,
                HORI_ASCENDER,
                ADVANCE_PX,
                len(png),
            )
        )
        cbdt.extend(png)
    rel_offsets.append(len(cbdt) - image_data_offset)

    # CBLC IndexSubTable format 1: header (8 bytes) + (last - first + 2) uint32 offsets
    subtable_header = struct.pack(">HHI", 1, 17, image_data_offset)
    subtable_offsets = b"".join(struct.pack(">I", off) for off in rel_offsets)
    index_subtable = subtable_header + subtable_offsets

    # IndexSubTableArray (1 entry, 8 bytes): firstGlyphIndex, lastGlyphIndex, additionalOffsetToIndexSubtable
    index_subtable_array_entry = struct.pack(">HHI", first_gid, last_gid, 8)
    index_tables_block = index_subtable_array_entry + index_subtable

    # CBLC header (8 bytes) + 1 BitmapSizeRecord (48 bytes) + index_tables_block
    index_subtable_list_offset = 8 + 48
    hori_metrics = struct.pack(
        ">bbBBBBbbbbbb",
        HORI_ASCENDER,   # ascender
        HORI_DESCENDER,  # descender
        ADVANCE_PX,      # widthMax
        1, 0, 0,         # caretSlopeNumerator, Denominator, caretOffset
        0, 0,            # minOriginSB, minAdvanceSB
        HORI_ASCENDER,   # maxBeforeBL
        HORI_DESCENDER,  # minAfterBL
        0, 0,            # pad1, pad2
    )
    vert_metrics = b"\x00" * 12

    bitmap_size_record = (
        struct.pack(">IIII", index_subtable_list_offset, len(index_tables_block), 1, 0)
        + hori_metrics
        + vert_metrics
        + struct.pack(">HHBBBB", first_gid, last_gid, PPEM, PPEM, 32, 1)
    )
    assert len(bitmap_size_record) == 48

    cblc = struct.pack(">II", 0x00030000, 1) + bitmap_size_record + index_tables_block
    return bytes(cbdt), bytes(cblc)


def assemble_ttf(tables: dict[str, bytes]) -> bytes:
    tags = sorted(tables.keys())
    num_tables = len(tags)
    max_pow2 = 2 ** int(math.floor(math.log2(num_tables)))
    search_range = max_pow2 * 16
    entry_selector = int(math.floor(math.log2(num_tables)))
    range_shift = num_tables * 16 - search_range

    header = struct.pack(">IHHHH", 0x00010000, num_tables, search_range, entry_selector, range_shift)
    directory = bytearray()
    body = bytearray()
    offset = 12 + num_tables * 16
    head_offset = 0

    for tag in tags:
        data = tables[tag]
        if tag == "head":
            head_offset = offset
        csum = table_checksum(data)
        directory.extend(struct.pack(">4sIII", tag.encode("ascii"), csum, offset, len(data)))
        body.extend(data)
        pad = (4 - len(data) % 4) % 4
        body.extend(b"\x00" * pad)
        offset += len(data) + pad

    font = bytearray(header + directory + body)
    whole_csum = table_checksum(bytes(font))
    adj = (0xB1B0AFBA - whole_csum) & 0xFFFFFFFF
    font[head_offset + 8 : head_offset + 12] = struct.pack(">I", adj)
    return bytes(font)


def sync_sworkstyle_config(mappings: list[tuple[str, str, str]]) -> None:
    """Update the managed custom-icons block in ~/.config/sworkstyle/config.toml."""
    if not SWORK_CONFIG_PATH.exists():
        return

    text = SWORK_CONFIG_PATH.read_text(encoding="utf-8")

    # Strip previous managed block if present.
    pattern = re.compile(
        re.escape(BEGIN_MARKER) + r".*?" + re.escape(END_MARKER) + r"\n?",
        flags=re.DOTALL,
    )
    text = pattern.sub("", text)

    # Remove any manual duplicate entries for app_ids now owned by icons.toml.
    managed_ids = {app_id for _, app_id, _ in mappings}
    cleaned_lines = []
    for line in text.splitlines():
        m = re.match(r"""^\s*['"]([^'"]+)['"]\s*=""", line)
        if m and m.group(1) in managed_ids:
            continue
        cleaned_lines.append(line)
    text = "\n".join(cleaned_lines) + "\n"

    block_lines = [BEGIN_MARKER]
    for name, app_id, char in mappings:
        block_lines.append(f"'{app_id}' = '{char}'  # {name} (U+{ord(char):04X})")
    block_lines.append(END_MARKER)
    block = "\n".join(block_lines) + "\n"

    if "[matching]" in text:
        text = text.replace("[matching]\n", "[matching]\n" + block, 1)
    else:
        text = text.rstrip() + "\n\n[matching]\n" + block

    SWORK_CONFIG_PATH.write_text(text, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build SworkstyleIcons color TTF font from icons.toml")
    parser.add_argument("--output", type=Path, default=DEFAULT_FONT_PATH)
    parser.add_argument("--no-reload", action="store_true", help="Skip fc-cache and Waybar/sworkstyle reload")
    args = parser.parse_args()

    if not MANIFEST_PATH.exists():
        print(f"Manifest not found: {MANIFEST_PATH}", file=sys.stderr)
        return 1

    manifest = tomllib.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    icons_cfg = manifest.get("icons", {})
    if not icons_cfg:
        print("No [icons.*] entries found in icons.toml", file=sys.stderr)
        return 1

    png_glyphs: list[bytes] = []
    # Map space (gid 1) and LRO/PDF directional marks (gid 2) so Pango never synthesizes
    # giant fallback spaces when shaping runs adjacent to custom icons.
    codepoints: list[tuple[int, int]] = [
        (0x0020, 1),
        (0x202C, 2),
        (0x202D, 2),
    ]
    swork_mappings: list[tuple[str, str, str]] = []
    first_icon_gid = 3

    for idx, (name, spec) in enumerate(icons_cfg.items()):
        cp = BASE_CODEPOINT + idx
        gid = first_icon_gid + idx
        img_path = Path(os.path.expanduser(spec["image"]))
        if not img_path.exists():
            print(f"Missing image for {name}: {img_path}", file=sys.stderr)
            return 1

        png_bytes = render_icon_png(
            img_path,
            rounded_badge=bool(spec.get("rounded_badge", False)),
            strip_bg=bool(spec.get("strip_bg", False)),
            padding=int(spec.get("padding", 2)),
        )
        png_glyphs.append(png_bytes)
        codepoints.append((cp, gid))

        app_ids = spec["app_id"]
        if isinstance(app_ids, str):
            app_ids = [app_ids]
        for aid in app_ids:
            swork_mappings.append((name, aid, chr(cp)))

        print(f"  {name:14} -> U+{cp:04X} ({len(png_bytes):5d} B)  {app_ids}")

    codepoints.sort()
    num_glyphs = first_icon_gid + len(png_glyphs)
    cbdt, cblc = build_cbdt_cblc(png_glyphs, first_gid=first_icon_gid)

    tables = {
        "head": build_head(),
        "hhea": build_hhea(num_glyphs),
        "maxp": build_maxp(num_glyphs),
        "OS/2": build_os2(codepoints[0][0], codepoints[-1][0]),
        "hmtx": build_hmtx(len(png_glyphs)),
        "cmap": build_cmap(codepoints),
        "name": build_name(FONT_FAMILY),
        "post": build_post(),
        "CBLC": cblc,
        "CBDT": cbdt,
    }

    ttf_bytes = assemble_ttf(tables)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(ttf_bytes)
    print(f"Wrote {args.output} ({len(ttf_bytes)} bytes, {len(png_glyphs)} icons)")

    sync_sworkstyle_config(swork_mappings)
    print(f"Updated {SWORK_CONFIG_PATH}")

    if not args.no_reload:
        subprocess.run(["fc-cache", "-f", str(args.output.parent)], check=False)
        if os.environ.get("SWAYSOCK"):
            scripts = HOME / ".config" / "sway" / "scripts"
            subprocess.run(["swaymsg", "exec", str(scripts / "launch-sworkstyle.sh")], check=False)
            subprocess.run(["swaymsg", "exec", str(scripts / "launch-waybar.sh")], check=False)
        elif SWORK_CONFIG_PATH.exists():
            os.utime(SWORK_CONFIG_PATH, None)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
