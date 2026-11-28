/* SPDX-License-Identifier: MIT */
#ifndef HG_GRAPHICS_MEMORY_H
#define HG_GRAPHICS_MEMORY_H
#include <stddef.h>
#include <stdint.h>
#include <ntr_host.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef enum { HG_VERTEX_ARENA, HG_DRAW_ARENA } HG_GraphicsArenaKind;
/* Fixed-capacity process-lifetime arenas. Reset clears logical vectors, never
 * releases/reallocates their storage. Arena release is intentionally a no-op. */
void *HG_GraphicsAllocateArena(size_t bytes, HG_GraphicsArenaKind kind);
void HG_GraphicsReleaseArena(void *address);
int HG_GraphicsWaitArena(const void *address);
/* CPU must relinquish its borrow before overwriting shared texture VRAM.
 * The native frame adapter does this before HBlank/VBlank callbacks. */
int HG_GraphicsFinishReads(void);
HG_G3Registers *HG_G3BeginSharedRegisters(void);
int HG_G3SubmitShared(const G3NativeVertex *,size_t,const HG_G3Draw *,size_t,
                      const uint8_t *,size_t,const HG_G3Registers *);
typedef struct {
    uint64_t buffers,textures,shared_views,arenas;
    uint64_t vertex_copy_bytes,draw_copy_bytes,vram_copy_bytes,scanline_copy_bytes,output_copy_bytes;
    uint64_t shared_submissions,presented_frames,texture_borrowed;
} HG_GraphicsMemoryStats;
HG_GraphicsMemoryStats HG_GraphicsGetMemoryStats(void);
#ifdef __cplusplus
}
#endif
#endif
