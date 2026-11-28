"""Guarded native filesystem and overlay lifecycle transformations."""

def replace_once(text, old, new):
    count = text.count(old)
    if count != 1:
        raise ValueError(
            f"SDK overlay adaptation drift: expected one occurrence, got {count}: {old[:90]!r}"
        )
    return text.replace(old, new, 1)


def overlay_core(source):
    start = source.index("BOOL FSi_LoadOverlayInfoCore (")
    end = source.index("BOOL FS_LoadOverlayInfo (", start)

    before = source[:start]
    core = source[start:end]
    after = source[end:]

    core = replace_once(
        core,
        "        CARDRomRegion pr[1];",
        """        CARDRomRegion pr[1];
        uint8_t disk[HG_DS_OVERLAY_RECORD_SIZE];""",
    )

    core = replace_once(
        core,
        "pos = (u32)id * sizeof(FSOverlayInfoHeader);",
        "pos = (u32)id * HG_DS_OVERLAY_RECORD_SIZE;",
    )

    core = replace_once(
        core,
        "if (pos >= pr->length)",
        """if (pos > pr->length ||
            pr->length - pos < HG_DS_OVERLAY_RECORD_SIZE)""",
    )

    core = replace_once(
        core,
        """FS_ReadFile(file, p_ovi, sizeof(FSOverlayInfoHeader)) !=
                    sizeof(FSOverlayInfoHeader)""",
        """FS_ReadFile(file, disk, sizeof(disk)) !=
                    sizeof(disk)""",
    )

    core = replace_once(
        core,
        """                (void)FS_CloseFile(file);
                p_ovi->target = target;""",
        """                (void)FS_CloseFile(file);
                HG_ApplyOverlayDiskRecord(
                    &p_ovi->header, HG_DecodeOverlayRecord(disk));
                p_ovi->target = target;""",
    )

    helper = """
#include "overlay_disk_format.h"

/*
 * DS addresses are original 32-bit address-space values, not Mach-O
 * execution addresses. Preserve the numeric values during decoding.
 */
static void HG_ApplyOverlayDiskRecord(
    FSOverlayInfoHeader *dst, HGDSOverlayRecord src)
{
    dst->id = src.id;
    dst->ram_address = (u8 *)(uintptr_t)src.ram_address;
    dst->ram_size = src.ram_size;
    dst->bss_size = src.bss_size;
    dst->sinit_init =
        (FSOverlayInitFunc *)(uintptr_t)src.sinit_init;
    dst->sinit_init_end =
        (FSOverlayInitFunc *)(uintptr_t)src.sinit_init_end;
    dst->file_id = src.file_id;
    dst->compressed = HG_OverlayCompressedSize(src);
    dst->flag = HG_OverlayFlags(src);
}

"""
    return before + helper + core + after


def adapt_attached(source):
    """Preserve native attached-table addresses and decode DS records."""

    source = replace_once(
        source,
        '#include "overlay_disk_format.h"',
        """#include "overlay_disk_format.h"

#if defined(SDK_PORT) && SDK_VERSION_MAJOR == 4
static const uint8_t *hg_attached_ovt9;
static const uint8_t *hg_attached_ovt7;
#endif
""",
    )

    start = source.index("BOOL FS_LoadOverlayInfo (")
    end = source.index("BOOL FS_LoadOverlayImageAsync", start)
    before, lookup, after = source[:start], source[start:end], source[end:]

    # SDK 4 and SDK 5 contain similar expressions. Adapt only SDK 4.
    sdk4, separator, sdk5 = lookup.partition(
        "#elif SDK_VERSION_MAJOR == 5"
    )
    if not separator:
        raise ValueError("SDK version boundary missing")


    sdk4 = replace_once(
        sdk4,
        "        if (pr->offset) {",
        """#if defined(SDK_PORT)
        const uint8_t *const hg_table =
            target == MI_PROCESSOR_ARM9
                ? hg_attached_ovt9 : hg_attached_ovt7;
        /* FSi_InitRom clears the registered length on reinitialization. */
        if (hg_table && pr->length != 0) {
#else
        if (pr->offset) {
#endif""",
    )

    sdk4 = replace_once(
        sdk4,
        "const u32 pos = (u32)id * sizeof(FSOverlayInfoHeader);",
        "const size_t pos = (size_t)id * HG_DS_OVERLAY_RECORD_SIZE;",
    )

    sdk4 = replace_once(
        sdk4,
        "if (pos >= pr->length)",
        """if (pos > pr->length ||
                pr->length - pos < HG_DS_OVERLAY_RECORD_SIZE)""",
    )

    sdk4 = replace_once(
        sdk4,
        """MI_CpuCopy8((const void *)(pr->offset + pos), p_ovi, sizeof(FSOverlayInfoHeader));""",
        """#if defined(SDK_PORT)
                HG_ApplyOverlayDiskRecord(
                    &p_ovi->header,
                    HG_DecodeOverlayRecord(hg_table + pos));
#else
                MI_CpuCopy8((const void *)(pr->offset + pos),
                            p_ovi, sizeof(FSOverlayInfoHeader));
#endif""",
    )

    source = before + sdk4 + separator + sdk5 + after

    start = source.index("void FS_AttachOverlayTable (")
    before, attach = source[:start], source[start:]

    # Keep SDK 5 unchanged; its table representation is separate.
    sdk4_attach, separator, sdk5_attach = attach.partition(
        "#elif SDK_VERSION_MAJOR == 5"
    )
    if not separator:
        raise ValueError("SDK 4 attached-table boundary missing")

    sdk4_attach = replace_once(
        sdk4_attach,
        "pr->offset = (u32)ptr;",
        """#if defined(SDK_PORT)
        if (target == MI_PROCESSOR_ARM9) {
            hg_attached_ovt9 = (const uint8_t *)ptr;
        } else {
            hg_attached_ovt7 = (const uint8_t *)ptr;
        }
        pr->offset = 0;
#else
        pr->offset = (u32)ptr;
#endif""",
    )

    return before + sdk4_attach + separator + sdk5_attach


def adapt_native_unload(source):
    start = source.index("BOOL FS_UnloadOverlay (")
    end = source.index("#else", start)
    before, body, after = source[:start], source[start:end], source[end:]

    old = """            FSOverlayInfo ovi;
            if (!FS_LoadOverlayInfo(&ovi, target, id) || !FS_UnloadOverlayImage(&ovi))
                return FALSE;"""

    new = """#if defined(SDK_PORT)
            /*
             * Registered native images are already mapped by dyld.
             * Retain the original checked FS_UnloadOverlayImage path,
             * but do not require absent retail-ROM overlay metadata.
             */
            if (target == MI_PROCESSOR_ARM9 && HG_GetOverlayImage(id)) {
                FSOverlayInfo native_ovi = {0};
                native_ovi.header.id = id;
                native_ovi.target = target;
                return FS_UnloadOverlayImage(&native_ovi);
            }
#endif
""" + old

    if body.count(old) != 1:
        raise ValueError("Original SDK unload path changed")
    return before + body.replace(old, new, 1) + after


def rom(source):
    old = "\tCARD_ReadRomAsync(fsi_default_dma_no, (const void *)src, dst, len, FSi_OnRomReadDone, p_arc);\n\treturn FS_RESULT_PROC_ASYNC;"
    if source.count(old) != 1:
        raise ValueError("Native ROM read adaptation drift")
    return source.replace(old, """#if SDK_VERSION_MAJOR == 4 && defined(SDK_PORT) && defined(SDK_AARCH64) && defined(SDK_BUILD_MACOS)
    /* Host pread completes directly. Keep CARD serialization and full-width
     * buffers, but avoid a worker handoff and OS_SleepThread's 1 ms polling
     * for every FAT entry, NARC header and resource read. The FS dispatcher
     * also supports immediate completion of asynchronous file commands. */
    (void)p_arc;
    CARD_ReadRom(fsi_default_dma_no, (const void *)(uintptr_t)src, dst, len);
    return CARD_IsPulledOut() ? FS_RESULT_ERROR : FS_RESULT_SUCCESS;
#else
""" + old + "\n#endif", 1)


def overlay(source):
    return adapt_native_unload(adapt_attached(overlay_core(source)))
