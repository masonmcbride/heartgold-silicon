"""Adapt the pinned ARM7 WVR loader, without advertising an absent WM backend."""
import hashlib
import pathlib
import re
import sys

source, output = map(pathlib.Path, sys.argv[1:])
text = source.read_text()
assert hashlib.sha256(source.read_bytes()).hexdigest() == "a075af29fcf7e0eced4f1b62ac1a3475849f2d0050e67d20dd046a4fa9b62175", "review changed ARM7 WVR source"


def change(old, new):
    global text
    assert text.count(old) == 1, old
    text = text.replace(old, new)


change('#include <nitro/types.h>', '#include <nitro.h>\n#include <stdint.h>\n#include <stdio.h>\n#include <pthread.h>\n#include <ntr_host.h>\nextern pthread_mutex_t osiThreadMutex;')
change('#include <nitro/pxi/fifo_shared.h>', '#include <nitro/pxi/common/fifo.h>')
change('#define REG_POWCNT2  (*(volatile u16 *)0x04000304)', '#define REG_POWCNT2 s_reg_SND_POWCNT')
# The native OS thread record and pointers cannot inhabit the DS byte-sized BSS.
change('extern u8 WVR_BSS_START[]; // +0 initialized flag, +8 heap handle, +16 0xA4 bytes cleared by WVR_Init', '')
change('extern u8 wvrWlStack[0x600];', 'static struct { u8 thread[0x400]; u8 wl[0x600]; } wvrStacks;\n#define wvrWlStack wvrStacks.wl')
change('    *(s32 *)(WVR_BSS_START + 8) = heapHandle;\n    *WVR_BSS_START = 1;\n    MI_CpuFill8(WVR_BSS_START + 16, 0, 0xA4);',
       '    wvrStatus.callback = (void *)(intptr_t)heapHandle;\n    wvrStatus.state = WVR_STATE_IDLE;\n    MI_CpuFill8(&wvrThread, 0, sizeof(wvrThread));')
# Use the existing, separate ARM7 simulator transport. WM payloads are pointers;
# WVR payloads remain 32-bit protocol words.
change('void PXI_SetFifoRecvCallback(int tag, void *callback);', '')
change('int PXI_SendWordByFifo(int tag, u32 data, int error);', '')
change('void PMi_SetLED(int led);', '')
text = text.replace('PM_SetLEDPattern(', 'HG_WvrArm7SetLEDPattern(')
text = text.replace('PMi_SetLED(', 'HG_WvrArm7SetLED(')
text = text.replace('PXI_SetFifoRecvCallback(', 'PXI_SetFifoRecvCallback7(')
text = text.replace('PXI_SendWordByFifo(', 'PXI_SendWordByFifo7(')
text = text.replace('void WvrPxiReceiveCallback(int tag, u32 word, int error)', 'void WvrPxiReceiveCallback(PXIFifoTag tag, uPtr word, BOOL error)')
text = text.replace('void WvrPxiWmSubstituteCallback(int tag, void *buf, int error)', 'void WvrPxiWmSubstituteCallback(PXIFifoTag tag, uPtr data, BOOL error)')
change('    u16 *p = buf;\n    u16 command = *p;\n    if (p) {', '    u16 *p = (u16 *)data;\n    if (p) {\n        u16 command = *p;')
change('(u32)p, FALSE', '(uPtr)p, FALSE')
change('    WvrInitParam param;', '    WvrInitParam param = {0};')
# Use the actual WL declaration. The ARM32 WVR spelling uses integer slots
# for queue pointers/heap unions and is not an LP64 ABI for WL_InitDriver.
wl_header = (source.parents[2] / 'include/wl_internal.h').read_text()
wl_records = []
for name in ('WlHeapParam', 'WlInitParam'):
    match = re.search(r'typedef struct ' + name + r' \{.*?\} ' + name + r';', wl_header, re.S)
    assert match, name
    wl_records.append(match[0])
old_param = re.search(r'typedef struct WvrInitParam \{.*?\} WvrInitParam;', text, re.S)
assert old_param
change(old_param[0], '#include "wl_init_layout.h"\ntypedef WlInitParam WvrInitParam;')
for old, new in (('param.unk_0c', 'param.priority'), ('param.unk_20', 'param.heap.mode'),
                 ('param.unk_24', 'param.heap.source.arena'), ('param.staElement', 'param.camTable'),
                 ('param.unk_30', 'param.camTableSize')):
    assert old in text, old
    text = text.replace(old, new)
change('    param.callback = callback;', '    param.heap.sink.heap = (u32)(intptr_t)callback;')
# SDK_PORT starts its host worker at OS_CreateThread rather than wakeup, and
# its worker wrapper calls OS_ExitThread when the entry returns. Preserve the
# original WAITING -> READY -> TERMINATED sequence and exit exactly once.
for name in ('WvrStartUpThread', 'WvrTerminateThread'):
    change(f'void {name}(void *arg) {{', f'void {name}(void *arg) {{\n    while (wvrThread.state == OS_THREAD_STATE_WAITING) HG_Delay(1);')
assert text.count('    OS_ExitThread();') == 2
text = text.replace('    OS_ExitThread();', '    return; /* Native SDK worker performs OS_ExitThread exactly once. */')
# Host IRQ masking is thread-local; use the SDK's thread-list mutex while
# reading membership, matching its insertion/removal synchronization.
start = text.index('int WvrCheckThreadRunning(OSThread *thread) {')
end = text.index('\nvoid WvrPxiReceiveCallback(', start)
block = text[start:end]
block = block.replace('    for (p =', '    pthread_mutex_lock(&osiThreadMutex);\n    for (p =')
block = block.replace('                return 1;', '                pthread_mutex_unlock(&osiThreadMutex);\n                return 1;')
block = block.replace('                return 0;', '                pthread_mutex_unlock(&osiThreadMutex);\n                return 0;')
block = block.replace('    }\n    return 0;', '    }\n    pthread_mutex_unlock(&osiThreadMutex);\n    return 0;')
text = text[:start] + block + text[end:]
# Native VRAM is a host allocation, not an executable ARM7 image. No driver
# shelter image is installed by this bootstrap; reject such an image explicitly.
change('        MIi_CpuCopyFast(wvrStatus.image, (u32 *)0x06000000, wvrStatus.imageSize);', '        __builtin_trap(); /* ARM7 executable images require native providers. */')
change('        MIi_CpuClearFast(0, (u32 *)0x06000000, wvrStatus.imageSize);', '        __builtin_trap(); /* See startup image admission above. */')


def veneer(match):
    result, name, args, target = match.groups()
    callargs = {'__VENEER_WMSP_Init': 'param, config'}.get(name, '')
    return f'{result} {name}({args}) {{ ' + ('return ' if result.strip() != 'void' else '') + f'{target}({callargs}); }}'


text, count = re.subn(r'asm (void|OSThread \*)\s*(__VENEER_\w+)\(([^)]*)\)\s*\{\s*ldr pc, =(\w+)\s*\}', veneer, text)
assert count == 6, count
# Do not link a different SDK's WMSPWork under the original WmspWork ABI.
# This port can advertise readiness only once a complete original backend has
# native implementations, admitted through one explicit typed contract.
imports = dict(WMSP_Init='init', WMSP_CancelVAlarm='cancelVAlarm', WMSP_CancelAllAlarms='cancelAllAlarms',
               WMSP_GetRequestThread='requestThread', WMSP_GetIndicateThread='indicateThread',
               WL_Terminate='terminate', WMSP_GetBuffer4Callback2Wm9='callbackBuffer',
               WMSP_ReturnResult2Wm9='returnResult', HG_WvrArm7SetLEDPattern='setLEDPattern', HG_WvrArm7SetLED='setLED')
prefix = '''#include "wvr_arm7.h"
#include <stddef.h>
_Static_assert(__builtin_types_compatible_p(__typeof__(&WvrPxiReceiveCallback), PXIFifoCallback), "native WVR PXI ABI");
_Static_assert(__builtin_types_compatible_p(__typeof__(&WvrPxiWmSubstituteCallback), PXIFifoCallback), "native WM PXI ABI");
_Static_assert(offsetof(WvrStatus, image) == 8 && sizeof(WvrStatus) == 32, "native WVR status");
_Static_assert(offsetof(WvrInitParam, requestQueue) == 24 && offsetof(WvrInitParam, indicateQueue) == 32, "native WL queue pointers");
_Static_assert(offsetof(WvrInitParam, heap) == 48 && offsetof(WvrInitParam, camTable) == 72 && sizeof(WvrInitParam) == 88, "native original WL init block");
static const HG_WvrArm7Backend *HG_wvrBackend;
'''
prefix += '\n'.join(f'#define {name} HG_wvrBackend->{field}' for name, field in imports.items())
prefix += '\n#define wmspW (*HG_wvrBackend->work)'
change('#pragma force_active on', prefix + '\n#pragma force_active on')
text += '''
WvrStatus wvrStatus;
OSThread wvrThread;
u8 wvrWlWork[0x700];
u8 wvrWlStaElement[0x1c0];

BOOL HG_WvrArm7Initialize(const HG_WvrArm7Backend *backend, s32 heapHandle) {
    if (HG_wvrBackend) return FALSE; /* Initialization owns live callbacks/BSS. */
    if (!backend || !backend->init || !backend->cancelVAlarm || !backend->cancelAllAlarms ||
        !backend->requestThread || !backend->indicateThread || !backend->terminate ||
        !backend->callbackBuffer || !backend->returnResult || !backend->work ||
        !backend->setLEDPattern || !backend->setLED) {
        fputs("ARM7 WVR unavailable: original native WMSP/WL backend is not linked; readiness withheld\\n", stderr);
        return FALSE;
    }
    HG_wvrBackend = backend;
    WVR_Init(heapHandle);
    return TRUE;
}
'''
output.parent.mkdir(parents=True, exist_ok=True)
internal = source.parents[2] / 'include/wmsp_internal.h'
header = internal.read_text().replace('#include "WM.h"', '#include <nitro/wm.h>')
header = re.sub(r'#include <nitro/(?:os|mi)/[^>]+>', '#include <nitro.h>', header)
header = header.replace('u32 MATH_CountPopulation(u32 value);', '')
header = header.replace('void PM_SetLEDPattern(int pattern);', '')
header = header.replace('void WMSP_Init(u8 *driver, u32 *config);',
                        'void WMSP_Init(struct WlInitParam *driver, u32 *config);')
header = '#include "wl_init_layout.h"\n' + header
(output.parent / 'wmsp_internal.h').write_text(header)
(output.parent / 'wl_init_layout.h').write_text(
    '#ifndef HG_WL_INIT_LAYOUT_H\n#define HG_WL_INIT_LAYOUT_H\n#include <nitro.h>\n' +
    '\n'.join(wl_records) + '\n#endif\n')
output.write_text(text)
