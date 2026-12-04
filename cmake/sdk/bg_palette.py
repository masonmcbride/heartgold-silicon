
"""Native extended background palette legalization."""
from pathlib import Path
import hashlib
import re
import sys

kind, src, dst, expected = sys.argv[1:]
src, dst = Path(src), Path(dst)
raw = src.read_bytes()

if hashlib.sha256(raw).hexdigest() != expected:
    raise ValueError("Pinned graphics source drift: " + str(src))

text = raw.decode("utf-8")

if kind == "decoder":
    declaration = "static void *getBgExtPlttVramBank(BOOL isSub);"
    assert text.count(declaration) == 1

    text = text.replace(
        declaration,
        "static u16 *HG_GetBgExtPalette(BOOL isSub, u32 slot, u32 palette);"
    )

    pattern = (
        r"const u32 PaletteSize = 256 \* 2;\s*"
        r"const u32 SlotSize = PaletteSize \* 16;\s*"
        r"if \(isSub\) \{[^{}]*\}\s*"
        r"else \{[^{}]*\}"
    )

    text, count = re.subn(
        pattern,
        "curpal = HG_GetBgExtPalette(isSub, extpalslot, curtile >> 12);",
        text
    )

    assert count == 3, count

    helper = """
static u16 *HG_GetBgExtPalette(
    BOOL isSub, u32 slot, u32 palette
) {
    const u32 offset = slot * 0x2000 + palette * 0x200;

    if (slot >= 4 || palette >= 16)
        return NULL;

    if (isSub) {
        if (s_SIM_GXSubBgExtPltt != GX_VRAM_SUB_BGEXTPLTT_0123_H)
            return NULL;

        return (u16 *)((uPtr)HW_LCDC_VRAM_H + offset);
    }

    switch (s_SIM_GXBgExtPltt) {
    case GX_VRAM_BGEXTPLTT_0123_E:
        return (u16 *)((uPtr)HW_LCDC_VRAM_E + offset);

    case GX_VRAM_BGEXTPLTT_0123_FG:
        if (slot < 2)
            return (u16 *)((uPtr)HW_LCDC_VRAM_F + offset);
        return (u16 *)((uPtr)HW_LCDC_VRAM_G + offset - 0x4000);

    case GX_VRAM_BGEXTPLTT_01_F:
        if (slot < 2)
            return (u16 *)((uPtr)HW_LCDC_VRAM_F + offset);
        return NULL;

    case GX_VRAM_BGEXTPLTT_23_G:
        if (slot >= 2)
            return (u16 *)((uPtr)HW_LCDC_VRAM_G + offset - 0x4000);
        return NULL;

    default:
        return NULL;
    }
}
"""

    start = text.index(
        "static void *getBgExtPlttVramBank(BOOL isSub) {"
    )
    end = text.index("\n}", start) + 2

    text = text[:start] + helper + text[end:]

    assert "getBgExtPlttVramBank" not in text

    # Do not read unrelated VRAM when a palette slot is unmapped.
    assert text.count("SIM_u16ToRGB(curpal[color],") == 3

    text = text.replace(
        "SIM_u16ToRGB(curpal[color],",
        "SIM_u16ToRGB(curpal ? curpal[color] : 0,"
    )

elif kind == "transport":
    pattern = (
        r"(case GX_VRAM_BGEXTPLTT_23_G:\s*"
        r"sBGExtPlttLCDCBlk = HW_LCDC_VRAM_G;\s*)"
        r"#ifdef SDK_PORT\s*"
        r"sBGExtPlttLCDCOffset = 0;\s*"
        r"#else\s*"
        r"sBGExtPlttLCDCOffset = 0x4000;\s*"
        r"#endif"
    )

    text, count = re.subn(
        pattern,
        r"\g<1>sBGExtPlttLCDCOffset = 0x4000;",
        text
    )

    assert count == 1, count

else:
    raise ValueError(kind)

dst.parent.mkdir(parents=True, exist_ok=True)

if not dst.exists() or dst.read_text() != text:
    dst.write_text(text, encoding="utf-8")
