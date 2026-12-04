#!/usr/bin/env python3
"""Explicit, per-file native build adaptations of the pinned original sources.

No upstream writes. Every caller supplies one input and one deterministic output;
unknown files and changed expected fragments fail instead of silently drifting.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import importlib.util

_batch_spec = importlib.util.spec_from_file_location("native_coordinated", Path(__file__).with_name("native_coordinated.py"))
coordinated = importlib.util.module_from_spec(_batch_spec)
_batch_spec.loader.exec_module(coordinated)

_network_spec = importlib.util.spec_from_file_location("native_network_adapt", Path(__file__).with_name("native_network_adapt.py"))
native_network = importlib.util.module_from_spec(_network_spec)
_network_spec.loader.exec_module(native_network)


def replace(text, old, new, count=1):
    found = text.count(old)
    if found != count:
        raise ValueError(f"Expected {count} occurrence(s), found {found}: {old!r}")
    return text.replace(old, new)


# Only whole, pointer-bearing runtime objects belong here. In particular the
# fixed response/field buffers and the HTTP thread's stack are DS byte formats,
# not candidates for a blanket numeric-constant replacement.
DWC_NATIVE_EXTENTS = {
    'lib/NitroDWC/src/auth_client.c': (
        ('alloc(sStr_ALLOC_DWCauth, 0x13F4)', 'alloc(sStr_ALLOC_DWCauth, sizeof(AuthWork))'),
        ('MI_CpuFill8(gDwcAuthState.work, 0, 0x13F4)',
         'MI_CpuFill8(gDwcAuthState.work, 0, sizeof(*gDwcAuthState.work))'),
    ),
    'lib/NitroDWC/src/auth_netcheck.c': (
        ('alloc(sStr_ALLOC_DWCnetcheck, 0x11f4)', 'alloc(sStr_ALLOC_DWCnetcheck, sizeof(NetCheckWork))'),
        ('MI_CpuFill8(gDwcNetCheckState.work, 0, 0x11f4)',
         'MI_CpuFill8(gDwcNetCheckState.work, 0, sizeof(*gDwcNetCheckState.work))'),
        ('alloc(sStr_ALLOC_DWChttp, 0x1c14)', 'alloc(sStr_ALLOC_DWChttp, sizeof(NasHttp))'),
        ('alloc(sStr_ALLOC_Intwork, 0x1c20)', 'alloc(sStr_ALLOC_Intwork, sizeof(SvcLocWork))'),
        ('MI_CpuFill8(gDwcSvcLocWork, 0, 0x1c20)',
         'MI_CpuFill8(gDwcSvcLocWork, 0, sizeof(*gDwcSvcLocWork))'),
    ),
    'lib/NitroDWC/src/auth_request.c': (
        ('MI_CpuFill8(http, 0, 0x1C14)', 'MI_CpuFill8(http, 0, sizeof(*http))'),
    ),
    'lib/NitroDWC/src/auth_http.c': (
        ('MI_CpuFill8(http, 0, 0x1c14)', 'MI_CpuFill8(http, 0, sizeof(*http))'),
        ('MI_CpuFill8(&http->socket, 0, 100)', 'MI_CpuFill8(&http->socket, 0, sizeof(http->socket))'),
        ('MI_CpuFill8(ssl, 0, 0x830)', 'MI_CpuFill8(ssl, 0, sizeof(*ssl))'),
        ('MI_CpuFill8(buf, 0, 16)', 'MI_CpuFill8(buf, 0, sizeof(*buf))'),
        ('MI_CpuFill8(http->entry, 0, 0x100)', 'MI_CpuFill8(http->entry, 0, sizeof(http->entry))'),
    ),
}

# This private native ABI carries either an integer allocation kind or a named
# NAS identifier. uintptr_t preserves both without changing any DS byte record.
DWC_ABI_HEADERS = (
    'lib/include/dwc/auth_internal.h',
    'lib/include/dwc/net_common_internal.h',
    'include/wifi_setup/wifi_setup_connection_screens.h',
)
DWC_STATUS_STRINGS = (
    'sStr_HttpsNasTestNintendowifiNetAc_2', 'sStr_HttpsNasDevNintendowifiNetAc',
    'sStr_HttpsNasNintendowifiNetAc_4', 'sStr_0000', 'sStr_Empty',
)


def dwc_status_string_blocks(root, text):
    """Only the relocation-free contiguous original status-string range.

    This is deliberately not a conversion/admission of dwc_lib_data.o: its
    QueryReport/QRRecord storage still has an independent native ABI blocker.
    """
    from native_data_ir import parse, raw_layout, native_blocks
    if hashlib.sha256(text.encode()).hexdigest() != 'e0c88d06b1d65fce3ded518163146af0699bbe74fa6480930ba3a17b7dcec810':
        raise ValueError('Original DWC data changed')
    source = root / 'lib/NitroDWC/asm/dwc_lib_data.s'
    sections, labels, refs = raw_layout(parse(source, text))
    start = labels[DWC_STATUS_STRINGS[0]]
    end = labels['sStr_HttpsDownload']
    if start[0] != '.data' or end[0] != '.data':
        raise ValueError('DWC strings original data section changed')
    if any(section == '.data' and start[1] <= offset < end[1] for section, offset in refs):
        raise ValueError('Unexpected relocation in DWC status strings')
    result = '.data\n'
    for index, name in enumerate(DWC_STATUS_STRINGS):
        section, offset = labels[name]
        following = labels[DWC_STATUS_STRINGS[index + 1]][1] if index + 1 < len(DWC_STATUS_STRINGS) else end[1]
        if section != '.data' or offset % 4:
            raise ValueError('DWC string alignment changed')
        result += '.public ' + name + '\n' + name + ':\n.byte '
        result += ','.join(map(str, sections[section][offset:following])) + '\n'
    return native_blocks(source, text=result)
DWC_REGISTERED_ALLOCATORS = (
    'WifiConnection', 'NintendoWfc', 'NintendoWfcUnused', 'GlobalTerminalApp_Dwc',
    'Gts', 'MysteryGiftWfc', 'WiiMessageSettings',
)
DWC_ABI_SOURCES = tuple('lib/NitroDWC/src/' + name + '.c' for name in (
    'net_common', 'auth_client', 'auth_http', 'auth_request', 'auth_netcheck',
    'ap_connect_control', 'ap_connect', 'dwc_login', 'match_command',
    'match_setup', 'match_connect', 'match_browse', 'friend_manager',
    'query_report_init', 'server_report',
)) + tuple('src/' + name for name in '''
global_terminal/global_terminal_socket.c stats_upload.c global_terminal/global_terminal_app.c
wifi_connection.c game_stats_request.c gts/gts.c
lobby/lobby_user_id_set.c lobby/ppw_lobby_initialize.cpp lobby/lobby_user_id_set_copy_nodes.cpp
lobby/lobby_requests.c lobby/lobby_event_vector_reallocate.c lobby/lobby_vector_growth.cpp
lobby/lobby_u32_vector_buffer.c lobby/lobby_u32_vector_reallocate.cpp lobby/lobby_chat_initialize.cpp
lobby/ppw_lobby_web_request_delete.c lobby/lobby_chat_on_disconnected.c
lobby/lobby_event_deque_destroy.cpp lobby/lobby_event_deque_capacity.cpp lobby/lobby_user_map.c
lobby/lobby_event_deque_map_buffer.c lobby/lobby_channel_map_insert_node.cpp
lobby/lobby_vip_vector_growth.c lobby/ppw_lobby_player_set_destroy_nodes.c
lobby/lobby_channel_map.c lobby/lobby_tree_nodes.c lobby/ppw_lobby_player_set.c
lobby/lobby_event_deque_map_destroy.c lobby/ppw_lobby_process.cpp lobby/ppw_lobby.cpp lobby/lobby_mem.c
nintendo_wfc_connect_unused.c nintendo_wfc_connect.c application/wii_message/wii_message_settings.c
application/main_menu/mystery_gift_wfc.c wifi_setup/wifi_setup_connection_menu.c
'''.split())


def dwc_native_qr_constructor_abi(relative, text):
    if relative != "lib/NitroDWC/src/query_report_init.c": return text
    source = Path(__file__).resolve().parent.parent / "upstream/pokeheartgold/lib/NitroDWC/src/server_report.c"
    original = source.read_text()
    parts = [span(original, a, b) for a,b in (
        ("typedef struct SockAddr {", "} SockAddr;"),
        ("typedef struct QRBuffer {", "} QRBuffer;"),
        ("typedef struct QRKeyList {", "} QRKeyList;"),
        ("typedef void (*QRServerKeyCallback)", ";"),
        ("typedef void (*QRIndexedKeyCallback)", ";"),
        ("typedef void (*QRKeyListCallback)", ";"),
        ("typedef int (*QRCountCallback)", ";"),
        ("typedef void (*QRErrorCallback)", ";"),
        ("typedef void (*QRNatCallback)", ";"),
        ("typedef void (*QRMessageCallback)", ";"),
        ("typedef void (*QRAddressCallback)", ";"),
        ("typedef struct QRRecord {", "} QRRecord;"),
    )]
    text = replace(text, span(text, "typedef struct QueryReport {", "} QueryReport;"),
                   "\n".join(parts) + "\ntypedef QRRecord QueryReport;")
    before = "u32 cb0, u32 cb1, u32 cb2, u32 cb3, u32 cb4, u32 cb5, u32 userData"
    after = ("QRServerKeyCallback cb0, QRIndexedKeyCallback cb1, QRIndexedKeyCallback cb2, "
             "QRKeyListCallback cb3, QRCountCallback cb4, QRErrorCallback cb5, void *userData")
    text = replace(text, before, after, count=2)
    text = replace(text, "QueryReport **out", "void **out", count=2)
    for i,field in enumerate(("serverKeyCallback","playerKeyCallback","teamKeyCallback",
                              "keyListCallback","countCallback","errorCallback")):
        text = replace(text, f"qr->callbacks[{i}]", "qr->"+field)
    for a,b in (("qr->userData","qr->param"),("qr->port = port;","qr->queryPort = port;"),
                ("0x6cfc, qr->masterAddr, 0","0x6cfc, &qr->masterAddr, 0")):
        text = replace(text,a,b)
    return text


def dwc_native_qr_caller_abi(relative, text):
    if relative != "lib/NitroDWC/src/match_setup.c": return text
    old = 'extern int qr2_init_socketA(void **reporting, int a, int b, const char *gameName, const char *secretKey, int c, int d, void *cb0, void *cb1, void *cb2, void *cb3, void *cb4, void *cb5, int e);'
    names = 'DWCi_QR2ServerKeyCallback, DWCi_QR2PlayerKeyCallback, DWCi_QR2TeamKeyCallback, DWCi_QR2KeyListCallback, DWCi_QR2CountCallback, DWCi_QR2AddErrorCallback'
    assert text.count(old) == 1 and text.count(names) == 1, "QR caller source drift"
    text = text.replace(old, 'typedef struct QRBuffer QRBuffer;\ntypedef struct QRKeyList QRKeyList;\ntypedef void (*HGQRServer)(u8, QRBuffer *, void *);\ntypedef void (*HGQRIndexed)(u8, int, QRBuffer *, void *);\ntypedef void (*HGQRKeyList)(int, QRKeyList *, void *);\ntypedef int (*HGQRCount)(int, void *);\ntypedef void (*HGQRError)(int, char *, void *);\nextern void DWCi_QR2ServerKeyCallback(int, void *);\nextern void DWCi_QR2PlayerKeyCallback(void);\nextern void DWCi_QR2TeamKeyCallback(void);\nextern void DWCi_QR2KeyListCallback(int, void *);\nextern int DWCi_QR2CountCallback(void);\nextern int DWCi_QR2AddErrorCallback(unsigned);\nstatic void HGQR_Server(u8 key, QRBuffer *buffer, void *param) { (void)param; DWCi_QR2ServerKeyCallback(key, buffer); }\nstatic void HGQR_Player(u8 key, int index, QRBuffer *buffer, void *param) { (void)key; (void)index; (void)buffer; (void)param; DWCi_QR2PlayerKeyCallback(); }\nstatic void HGQR_Team(u8 key, int index, QRBuffer *buffer, void *param) { (void)key; (void)index; (void)buffer; (void)param; DWCi_QR2TeamKeyCallback(); }\nstatic void HGQR_Keys(int type, QRKeyList *list, void *param) { (void)param; DWCi_QR2KeyListCallback(type, list); }\nstatic int HGQR_Count(int type, void *param) { (void)type; (void)param; return DWCi_QR2CountCallback(); }\nstatic void HGQR_Error(int error, char *message, void *param) { (void)message; (void)param; (void)DWCi_QR2AddErrorCallback((unsigned)error); }\n\nextern int qr2_init_socketA(void **reporting, int a, int b, const char *gameName, const char *secretKey, int c, int d, HGQRServer cb0, HGQRIndexed cb1, HGQRIndexed cb2, HGQRKeyList cb3, HGQRCount cb4, HGQRError cb5, void *param);', 1)
    return text.replace(names, 'HGQR_Server, HGQR_Player, HGQR_Team, HGQR_Keys, HGQR_Count, HGQR_Error', 1)


def dwc_native_callback_abi(relative, text):
    # Declaration-only changes: runtime allocation kinds are words, sizes remain
    # u32. Do not widen sizes, stored DS fields, packet records or heap indices.
    text = re.sub(r'(\bDWC_(?:Alloc|AllocEx|Free|Realloc|ReallocEx)\()int\b',
                  r'\1uintptr_t', text)
    text = re.sub(r'(\bDWC_(?:Alloc|AllocEx|Free|Realloc|ReallocEx)\(uintptr_t(?:\s+\w+)?\s*,\s*)int\b',
                  r'\1u32', text)
    text = re.sub(r'(\bDWC_Free\(uintptr_t[^;{}\n]*,\s*)int(\s*\))', r'\1u32\2', text)
    for prefix in DWC_REGISTERED_ALLOCATORS:
        for suffix in ('Alloc', 'Free'):
            name = prefix + ('' if prefix.endswith('_') else '_') + suffix
            text = re.sub(r'(\b' + name + r'\()int\b', r'\1uintptr_t', text)
    # Global Terminal's names do not have an underscore after Dwc.
    text = re.sub(r'(\bGlobalTerminalApp_Dwc(?:Alloc|Free)\()int\b', r'\1uintptr_t', text)
    text = re.sub(r'(\(\*(?:alloc|free)\)\()int\b', r'\1uintptr_t', text)
    if relative.endswith(('net_common_internal.h', 'ap_connect_control.c', 'wifi_setup_connection_screens.h')):
        text = re.sub(r'(\(\*(?:alloc|free)\)\(uintptr_t(?:\s+\w+)?\s*,\s*)int\b', r'\1u32', text)
        text = re.sub(r'(\(\*free\)\(uintptr_t[^;{}\n]*,\s*)int(\s*\))', r'\1u32\2', text)
    if relative == 'lib/include/dwc/auth_internal.h':
        text = replace(text, '(*NasAllocFunc)(char *name, int size)',
                       '(*NasAllocFunc)(uintptr_t name, u32 size)')
        text = replace(text, '(*NasFreeFunc)(char *name, void *ptr, int size)',
                       '(*NasFreeFunc)(uintptr_t name, void *ptr, u32 size)')
    # The named-to-word adapter is an object-pointer conversion, never a
    # function-pointer cast. Every label bit survives until the real allocator.
    if relative in DWC_NATIVE_EXTENTS:
        text, count = re.subn(r'\b(alloc|free|a|f|cb|allocFunc|freeFunc)\((sStr_\w+|label|value),',
                              r'\1((uintptr_t)\2,', text)
        if not count:
            raise ValueError('DWC named callback calls changed: ' + relative)
        text = text.replace('->free(sStr_', '->free((uintptr_t)sStr_')
    # Original DWCi_ProcessAuth passes login->token/challenge back into
    # DWCi_GPConnect. The original unconditional strcpy then aliases its
    # source and destination, which macOS fortified libc correctly traps.
    # Preserve distinct-buffer copies and all original login state changes.
    if relative == 'lib/NitroDWC/src/dwc_login.c':
        for field, argument in (('token', 'token'),
                                ('challenge', 'challenge')):
            original = (
                f'strcpy(gDwcLogin.state->{field}, {argument});'
            )
            replacement = (
                f'if (gDwcLogin.state->{field} != {argument}) '
                f'{original}'
            )
            if text.count(original) != 1:
                raise ValueError(
                    'DWC GPConnect copy invariant changed: ' + field
                )
            text = text.replace(original, replacement, 1)
    if relative in ('lib/NitroDWC/src/net_common.c', 'lib/NitroDWC/src/dwc_login.c'):
        text = text.replace('(NasAllocFunc)DWC_Alloc', 'DWC_Alloc')
        text = text.replace('(NasFreeFunc)DWC_Free', 'DWC_Free')
    # HG_GAMESPY_B0_TYPED_STATE
    _gamespy_spec = importlib.util.spec_from_file_location(
        'gamespy_b0_native', Path(__file__).with_name('gamespy_b0_native.py'))
    _gamespy_module = importlib.util.module_from_spec(_gamespy_spec)
    _gamespy_spec.loader.exec_module(_gamespy_module)
    _adapt_gamespy_b0 = _gamespy_module.adapt
    text = _adapt_gamespy_b0(relative, text)
    if relative == 'lib/NitroDWC/src/ap_connect_control.c':
        text = '#include <dwc/auth_internal.h>\n' + text
        for old, new in (
            ('    u32 *p8;', '    NetCheckCallbacks *p8;'),
            ('DWCi_AC_Alloc(8, 0xc)', 'DWCi_AC_Alloc(8, sizeof(NetCheckCallbacks))'),
            ('MIi_CpuClear32(0, (u32 *)DWCi_AC_Globals.p8, 0xc)',
             'MIi_CpuClear32(0, (u32 *)DWCi_AC_Globals.p8, sizeof(NetCheckCallbacks))'),
            ('p8[0] = (u32)param->alloc;', 'p8->alloc = param->alloc;'),
            ('p8[1] = (u32)param->free;', 'p8->free = param->free;'),
            ('p8[2] = 0;', 'p8->param = 0;'),
            ('ctx->free(8, p, 0xc)', 'ctx->free(8, p, sizeof(NetCheckCallbacks))'),
            ('DWCi_AC_Free(8, DWCi_AC_Globals.p8, 0xc)',
             'DWCi_AC_Free(8, DWCi_AC_Globals.p8, sizeof(NetCheckCallbacks))'),
        ):
            text = replace(text, old, new)
    if relative in ('src/wifi_setup/wifi_setup_connection_menu.c',
                    'include/wifi_setup/wifi_setup_connection_screens.h'):
        text = replace(text, 'WifiSetupConnectionTest_Alloc(void *arg, u32 size)',
                       'WifiSetupConnectionTest_Alloc(uintptr_t arg, u32 size)')
        text = replace(text, 'WifiSetupConnectionTest_Free(void *arg, void *ptr)',
                       'WifiSetupConnectionTest_Free(uintptr_t arg, void *ptr, u32 size)')
    return '#include <stdint.h>\n' + text


def drop(text, declaration):
    return replace(text, declaration, "\n" * declaration.count("\n"))


def span(text, first, last):
    if text.count(first) != 1:
        raise ValueError("Changed declaration start: " + first)
    start = text.index(first)
    end = text.index(last, start) + len(last)
    return text[start:end]


def party_actions(text):
    table = span(text, "static const u32 _02101CB8[] = {", "\n};")
    entries = re.findall(r"\[(PARTY_MON_CONTEXT_MENU_[A-Z0-9_]+)\] = \(u32\)(PartyMonContextMenuAction_\w+),", table)
    if len(entries) != 30 or len({name for name, _ in entries}) != 30:
        raise ValueError("Party action table changed")
    for name, callback in entries:
        # Replace exact table entries only: Take is a prefix of TakeMail.
        table = replace(table, f"[{name}] = (u32){callback},", f"[{name}] = {name},")
    return entries, table


def callbacks(text, expected):
    """Only the NNS sound heap's native callback payloads carry pointers."""
    text, count = re.subn(r"\bu32 (data[12])\b", r"uintptr_t \1", text)
    if count != expected:
        raise ValueError("Sound callback payload declarations changed")
    return "#include <stdint.h>\n" + text


# Only these inspected declarations are replaced by native stdio/string headers.
# Calls, unrelated prototypes, and fortified macros remain untouched.
LIBC_DECLARATIONS = {
    'src/field/area_data.c': ('int sprintf(char *buf, const char *fmt, ...);',),
    'src/field/field_texture_manager.c': ('int sprintf(char *buf, const char *fmt, ...);',),
    'src/game_stats_request.c': ('extern int strncmp(const char *a, const char *b, u32 n);', 'extern int sprintf(char *dest, const char *format, ...);'),
    'src/lobby/lobby_channel_map_insert_node.cpp': ('extern "C" int printf(const char *, ...);',),
    'src/lobby/lobby_char_vector_append_fill_slow.cpp': ('extern "C" void *memset(void *p, int c, u32 n);', 'extern "C" void *memcpy(void *d, const void *s, u32 n);'),
    'src/lobby/lobby_char_vector_assign.cpp': ('void *memmove(void *, const void *, u32);',),
    'src/lobby/lobby_char_vector_init_range.cpp': ('extern "C" void *memmove(void *, const void *, unsigned);',),
    'src/lobby/lobby_chat_channel_queries.cpp': ('extern "C" unsigned long strlen(const char *);',),
    'src/lobby/lobby_chat_enter_channel.cpp': ('extern "C" unsigned long strlen(const char *);',),
    'src/lobby/lobby_event_deque_capacity.cpp': ('int printf(const char *, ...);',),
    'src/lobby/lobby_event_deque_map_copy_to_array.cpp': ('extern "C" void *memmove(void *, const void *, u32);',),
    'src/lobby/lobby_u32_vector_assign_range.cpp': ('extern "C" void *memmove(void *, const void *, u32);',),
    'src/lobby/lobby_vector_growth.cpp': ('void *memset(void *, int, unsigned);', 'void *memcpy(void *, const void *, unsigned);'),
    'src/lobby/ppw_lobby.cpp': ('int printf(const char *, ...);', 'extern "C" int strcmp(const char *, const char *);'),
    'src/lobby/ppw_lobby_leave_sub_channel.cpp': ('extern "C" int memcmp(const void *, const void *, unsigned);',),
    'src/lobby/ppw_lobby_players_set_self.cpp': ('extern "C" int memcmp(const void *, const void *, u32);',),
    'src/lobby/ppw_lobby_start_recruit.cpp': ('extern "C" char *strncpy(char *, const char *, unsigned);',),
    'src/lobby/ppw_lobby_update_my_profile.cpp': ('extern "C" int memcmp(const void *, const void *, u32);',),
    'src/stats_upload.c': ('int snprintf(char *, u32, const char *, ...);', 'int sprintf(char *, const char *, ...);', 'int strncmp(const char *, const char *, size_t);'),
    'src/wifi_connection.c': ('extern int sprintf(char *dest, const char *format, ...);',),
    'lib/NitroDWC/src/ap_connect.c': ('extern int sprintf(char *, const char *, ...);',),
    'lib/NitroDWC/src/ap_connect_control.c': ('extern int strncmp(const char *, const char *, u32);',),
    'lib/NitroDWC/src/auth_http.c': ('extern int strncmp(const char *a, const char *b, u32 n);',),
    'lib/NitroDWC/src/dwc_main.c': ('extern char *strchr(const char *s, int c);',),
    'lib/NitroDWC/src/gp_api.c': ('extern void *memset(void *, int, u32);', 'extern int strcmp(const char *, const char *);'),
    'lib/NitroDWC/src/gp_buffer.c': ('extern int sprintf(char *, const char *, ...);', 'extern int strncmp(const char *, const char *, size_t);', 'extern char *strchr(const char *, int);'),
    'lib/NitroDWC/src/gp_connect.c': ('extern int sprintf(char *, const char *, ...);', 'extern char *strstr(const char *, const char *);', 'extern int strncmp(const char *, const char *, unsigned long);'),
    'lib/NitroDWC/src/gp_main.c': ('extern char *strstr(const char *, const char *);', 'extern int strncmp(const char *, const char *, size_t);'),
    'lib/NitroDWC/src/gp_operation.c': ('extern int sprintf(char *, const char *, ...);',),
    'lib/NitroDWC/src/gp_peer.c': ('extern int strncmp(const char *, const char *, unsigned);', 'extern int sprintf(char *, const char *, ...);', 'extern char *strstr(const char *, const char *);'),
    'lib/NitroDWC/src/gp_search.c': ('extern int strcmp(const char *, const char *);', 'extern char *strstr(const char *, const char *);', 'extern char *strcpy(char *, const char *);', 'extern void *memset(void *, int, u32);'),
    'lib/NitroDWC/src/gp_utility.c': ('extern int sprintf(char *, const char *, ...);', 'extern int strncmp(const char *, const char *, size_t);', 'extern int sscanf(const char *, const char *, ...);'),
    'lib/NitroDWC/src/gs_platform.c': ('extern void *memcpy(void *, const void *, u32);', 'extern void *memmove(void *, const void *, u32);', 'extern int sprintf(char *, const char *, ...);', 'extern void *memset(void *, int, u32);', 'extern int strcmp(const char *, const char *);'),
    'lib/NitroDWC/src/gt_connection.c': ('extern int sprintf(char *, const char *, ...);', 'extern char *strchr(const char *, int);'),
    'lib/NitroDWC/src/gt_socket.c': ('extern void *memcpy(void *, const void *, u32);', 'extern int memcmp(const void *, const void *, u32);'),
    'lib/NitroDWC/src/match_browse.c': ('extern int memcmp(const void *, const void *, u32);', 'extern int strncmp(const char *, const char *, u32);'),
    'lib/NitroDWC/src/match_command.c': ('extern char *strchr(const char *s, int c);',),
    'lib/NitroDWC/src/match_connect.c': ('extern int memcmp(const void *, const void *, u32);',),
    'lib/NitroDWC/src/nat_negotiate.c': ('extern int snprintf(char *, unsigned int, const char *, ...);', 'extern int sprintf(char *, const char *, ...);'),
    'lib/NitroDWC/src/net_common.c': ('extern int strncmp(const char *, const char *, u32);', 'extern char *strchr(const char *, int);'),
    'lib/NitroDWC/src/persist_data.c': ('extern int sprintf(char *, const char *, ...);', 'extern int strncmp(const char *, const char *, size_t);'),
    'lib/NitroDWC/src/query_report_init.c': ('int sprintf(char *, const char *, ...);',),
    'lib/NitroDWC/src/sb_server.c': ('extern int sprintf(char *buf, const char *fmt, ...);',),
    'lib/NitroDWC/src/sb_serverlist.c': ('extern int strncmp(const char *a, const char *b, u32 n);', 'extern int sprintf(char *buf, const char *fmt, ...);'),
    'lib/NitroDWC/src/server_report.c': ('extern int sprintf(char *buf, const char *fmt, ...);', 'extern int sscanf(const char *str, const char *fmt, ...);'),
    'lib/NitroDWC/src/transport.c': ('extern int memcmp(const void *, const void *, u32);', 'extern char *strncpy(char *, const char *, u32);'),
    'lib/include/dwc/chat_internal.h': ('char *strchr(const char *str, int c);', 'int sprintf(char *buf, const char *fmt, ...);', 'int vsprintf(char *buf, const char *fmt, va_list args);'),
    'lib/include/dwc/http_internal.h': ('char *strchr(const char *str, int c);', 'int strncmp(const char *a, const char *b, size_t n);', 'int sprintf(char *buf, const char *fmt, ...);', 'int sscanf(const char *str, const char *fmt, ...);', 'int fseek(void *file, long offset, int whence);', 'long ftell(void *file);', 'void rewind(void *file);', 'int fclose(void *file);', 'unsigned fread(void *buf, unsigned size, unsigned count, void *file);'),
}
# Native formatting owns size_t capacities and the host va_list ABI.
# Only these redundant DS declarations are removed; calls remain unchanged.
PRINTF_DECLARATIONS = {
    "lib/NitroDWC/src/net_common.c": ("extern int OS_SNPrintf(char *, u32, const char *, ...);",),
    "lib/include/nitro/os/printf.h": (
        "int OS_SNPrintf(char * dest, u32 len, const char * format, ...);",
        "int OS_VSNPrintf(char * dest, u32 len, const char * format, va_list va);"),
}

# Exact original declarations; all callers use the SDK's two-argument comparator.
QSORT_DECLARATIONS = {
    "src/pokeathlon/pokeathlon_circle_push.c": "void MATH_QSort(void *head, u32 num, u32 width, int (*compare)(const void *, const void *), void *stackBuffer);",
    "src/pokeathlon/pokeathlon_course_ceremony.c": "void MATH_QSort(void *head, u32 num, u32 width, int (*compare)(const void *, const void *), void *stackBuffer);",
    "src/pokeathlon/pokeathlon_disc_catch.c": "void MATH_QSort(void *head, u32 num, u32 size, s32 (*compare)(const void *, const void *), void *work);",
    "src/pokeathlon/pokeathlon_goal_roll_display.c": "void MATH_QSort(void *base, u32 count, u32 width, int (*compare)(const void *, const void *), void *context);",
    "src/pokeathlon/pokeathlon_ring_drop_display.c": "void MATH_QSort(void *base, u32 count, u32 width, int (*compare)(const void *, const void *), void *context);",
    "src/pokeathlon/pokeathlon_snow_throw.c": "void MATH_QSort(void *base, u32 count, u32 width, int (*compare)(const void *, const void *), void *context);",
    "src/application/pokewalker/pokewalker_event_log.c": "void MATH_QSort(void *base, u32 count, u32 width, int (*compare)(const void *, const void *, void *), void *context);",
}

# Header declarations contradict private definitions in their owning C files.
# Each record has an exact header prototype and local forward state:
# existing = retain it; needed = insert it; none = definition precedes all uses.
PRIVATE_FUNCTIONS = {
    'src/berry_pots_app_tasks.c': ('include/berry_pots_app_internal.h', (
        ('void BerryPotsApp_StartGrowthAnims(BerryPotsAppData *data);', 'needed'),
        ('u32 BerryPotsApp_SelectPotAction(BerryPotsAppData *data, u32 selection);', 'none'),
        ('u32 BerryPotsApp_HandleSelectPotKeys(BerryPotsAppData *data);', 'needed'),
        ('u32 BerryPotsApp_HandleSelectPotTouch(BerryPotsAppData *data, BOOL *touched);', 'needed'),
        ('BOOL BerryPotsApp_HandleWateringKeys(BerryPotsAppData *data);', 'needed'),
        ('BOOL BerryPotsApp_HandleWateringTouch(BerryPotsAppData *data, BOOL *touched);', 'needed'),
        ('int BerryPotsApp_GetTouchedPot(BerryPotsAppData *data);', 'needed'),
        ('int BerryPotsApp_GetSelectPotTouch(BerryPotsAppData *data);', 'needed'),
        ('u32 BerryPotsApp_GetPotMenuState(BerryPotsAppData *data);', 'needed'),
    )),
    'src/nintendo_wfc_connect_unused_session.c': ('include/nintendo_wfc_connect_unused.h', (
        ('enum NintendoWfcMainState NintendoWfcUnused_AskConnect(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_HandleConnectChoice(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_AskLogOut(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_HandleLogOutChoice(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartConnect(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitConnect(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartAuth(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitAuth(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_InitHttp(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_RequestInfo(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitInfo(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_RequestSetProfile(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitSetProfile(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_RequestRoomCount(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitRoomCount(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_AskChallengeRoom(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartChallengeRoomInput(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_HandleChallengeRoomInput(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintReceivingTrainers(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintRoomUnavailable(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_RequestTrainersDownload(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitTrainersDownload(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintTrainersReceived(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintSendingRecord(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_RequestUpload(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitUpload(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintRecordSent(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_AskLeadersRank(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartLeadersRankInput(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_HandleLeadersRankInput(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_AskLeadersRoom(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartLeadersRoomInput(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_HandleLeadersRoomInput(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintReceivingLeaders(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_RequestLeadersDownload(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitLeadersDownload(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintLeadersReceived(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartDisconnect(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartSave(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_Save(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_AskCancelChallenge(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_HandleCancelChallengeChoice(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_AskCancelDownload(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_HandleCancelDownloadChoice(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintDisconnecting(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_CloseConnection(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_PrintDisconnected(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_UnusedState_Idle(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_StartExit(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_UnusedState_HandleYesNo(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_ShowHttpError(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_Disconnect(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitMessage(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitMessageAndDelay(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_OpenYesNoPrompt(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_ShowDwcError(NintendoWfcUnused *wfc);', 'existing'),
        ('enum NintendoWfcMainState NintendoWfcUnused_WaitErrorDismiss(NintendoWfcUnused *wfc);', 'existing'),
    )),
    'src/wifi_plaza/wifi_plaza_history.c': ('include/wifi_plaza/wifi_plaza_internal.h', (
        ('u8 WiFiPlazaHistory_RemoveOldest(WiFiPlazaHistory *history);', 'existing'),
        ('void WiFiPlazaHistory_UpdateChecksum(WiFiPlazaHistory *history);', 'existing'),
        ('void WiFiPlazaHistory_CheckChecksum(WiFiPlazaHistory *history);', 'existing'),
    )),
    'src/wifi_plaza/wifi_plaza_news.c': ('include/wifi_plaza/wifi_plaza_internal.h', (
        ('void WiFiPlazaNewsSlots_Set(WiFiPlazaNewsSlots *slots, int slot, int state, int flags);', 'existing'),
        ('void WiFiPlazaNewsSlots_AddPlayer(WiFiPlazaNewsSlots *slots, int slot, int state, int flags);', 'existing'),
        ('void WiFiPlazaNewsSlots_RemovePlayer(WiFiPlazaNewsSlots *slots, int slot);', 'existing'),
        ('void WiFiPlazaNewsSlots_SetFlags(WiFiPlazaNewsSlots *slots, int slot, int flags);', 'existing'),
        ('void WiFiPlazaNewsSlots_SetLastJoined(WiFiPlazaNewsSlots *slots, int slot);', 'existing'),
        ('BOOL WiFiPlazaNewsSlots_IsOccupied(WiFiPlazaNewsSlots *slots, int slot);', 'existing'),
        ('int WiFiPlazaNewsSlots_GetGender(WiFiPlazaNewsSlots *slots, int slot);', 'existing'),
        ('BOOL WiFiPlazaNewsSlots_IsOwn(WiFiPlazaNewsSlots *slots, int slot);', 'existing'),
        ('BOOL WiFiPlazaNewsSlots_IsOldest(WiFiPlazaNewsSlots *slots, int slot);', 'existing'),
        ('int WiFiPlazaNewsSlots_GetFlags(WiFiPlazaNewsSlots *slots, int slot);', 'existing'),
        ('u16 WiFiPlazaNewsSlots_GetChange(WiFiPlazaNewsSlots *slots);', 'existing'),
        ('BOOL WiFiPlazaNewsSlots_IsLastJoined(WiFiPlazaNewsSlots *slots, u32 slot);', 'existing'),
        ('void WiFiPlazaNewsEventList_RemoveFirst(WiFiPlazaNewsEventList *list);', 'existing'),
        ('WiFiPlazaNewsEvent *WiFiPlazaNewsEventList_GetFreeEvent(WiFiPlazaNewsEventList *list, u16 rank);', 'existing'),
        ('void WiFiPlazaNewsEvent_InsertAfter(WiFiPlazaNewsEvent *at, WiFiPlazaNewsEvent *event);', 'existing'),
        ('void WiFiPlazaNewsEventList_Insert(WiFiPlazaNewsEventList *list, WiFiPlazaNewsEvent *event);', 'existing'),
        ('void WiFiPlazaNewsEventList_Remove(WiFiPlazaNewsEventList *list, WiFiPlazaNewsEvent *event);', 'existing'),
        ('void WiFiPlazaNewsEvent_Set(WiFiPlazaNewsEvent *event, u32 a, u32 b, u32 c, const PlayerProfile *player0, const PlayerProfile *player1, const PlayerProfile *player2, const PlayerProfile *player3, u16 slot0, u16 slot1, u16 slot2, u16 slot3, u32 timer, u32 rank, u32 type);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatChat(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatTapToyTrade(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatMinigameEntry(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatFootprintStamp(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatChecking(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatLobbyEventNotice(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatSpecialVisitor(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('BOOL WiFiPlazaNewsEvent_FormatMinigameResult(WiFiPlazaNewsEvent *event, const u8 *flags, MessageFormat *format, MsgData *msgData, String *out, enum HeapID heapID);', 'existing'),
        ('u16 WiFiPlazaNewsEvent_GetChatSlot(WiFiPlazaNewsEvent *event, u32 index);', 'existing'),
        ('u16 WiFiPlazaNewsEvent_GetTapToyTradeSlot(WiFiPlazaNewsEvent *event, u32 index);', 'existing'),
        ('u16 WiFiPlazaNewsEvent_GetMinigameEntrySlot(WiFiPlazaNewsEvent *event, u32 index);', 'existing'),
        ('u16 WiFiPlazaNewsEvent_GetFootprintStampSlot(WiFiPlazaNewsEvent *event, u32 index);', 'existing'),
        ('u16 WiFiPlazaNewsEvent_GetCheckingSlot(WiFiPlazaNewsEvent *event, u32 index);', 'existing'),
        ('u16 WiFiPlazaNewsEvent_GetLobbyEventNoticeSlot(WiFiPlazaNewsEvent *event, u32 index);', 'existing'),
        ('u16 WiFiPlazaNewsEvent_GetSpecialVisitorSlot(WiFiPlazaNewsEvent *event, u32 index);', 'existing'),
    )),
    'src/wifi_plaza/wifi_plaza_time_zone.c': ('include/wifi_plaza/wifi_plaza_internal.h', (
        ('void WiFiPlaza_GetLongitude(NARC *narc, enum HeapID heapID, int country, u16 region, s32 *longitude);', 'existing'),
    )),
}


def private_declarations(relative, text):
    """Remove allowlisted redundant exports; retain each original static body."""
    if relative in PRIVATE_FUNCTIONS:
        header, declarations = PRIVATE_FUNCTIONS[relative]
        include = '#include "' + header.removeprefix("include/") + '"'
        if text.count(include) != 1:
            raise ValueError("Private function include changed: " + relative)
        forwards = []
        for prototype, state in declarations:
            definition = "static " + prototype[:-1] + " {"
            forward = "static " + prototype
            if (state not in ("existing", "needed", "none")
                    or text.count(definition) != 1
                    or text.count(forward) != int(state == "existing")):
                raise ValueError("Private function ownership changed: " + prototype)
            if state != "existing":
                name = re.search(r"\b(\w+)\(", prototype)[1]
                used_before = re.search(r"\b" + re.escape(name) + r"\b", text).start() < text.index(definition)
                if used_before != (state == "needed"):
                    raise ValueError("Private function forward requirement changed: " + prototype)
            if state == "needed":
                forwards.append(forward)
        if forwards:
            text = replace(text, include, include + "\n\n" + "\n".join(forwards))
        return text
    for header, declarations in PRIVATE_FUNCTIONS.values():
        if relative == header:
            for prototype, _ in declarations:
                text = drop(text, prototype)
    return text


# Native emission of the original per-overlay static initializer arrays.
SINIT_CALLBACKS = {
    "src/application/ball_capsule_editor.c": "BallCapsuleEditor_LoadBattleOverlays",
    "src/battle/battle_main.c": "Battle_StaticInit",
}
# Explicit calls to ARM compiler arithmetic helpers become native compiler operations.
# Both signed divisors are positive constants; no divide-by-zero/overflow ABI changes.
COMPILER_OPERATIONS = {
    'src/pokeathlon/pokeathlon_hurdle_dash_race.c': ('a8f58df23bea1c02735274dd2d9a2cb1ad9018a54143b82416260229df609590', 's32 _s32_div_f(s32 num, s32 den);', '_s32_div_f((u8)(frames % 30) * 100, 30)', '(((u8)(frames % 30) * 100) / 30)'),
    'src/pokeathlon/pokeathlon_disc_catch.c': ('38bc8dd3ae61e1de6f293950e90fdcea4f1ff4c04b1b2399bc4e2da4e9024ef1', 's32 _s32_div_f(s32 dividend, s32 divisor);', '_s32_div_f(38 * (progress * (path - 7)), 1000)', '((38 * (progress * (path - 7))) / 1000)'),
    'src/pokeathlon/pokeathlon_relay_run.c': ('be57363f58345c75f3c257471584fef74e0a5c8863716b22b34e1e5e2421c993', 'f32 _fflt(int value);', '_fflt(VEC_Mag(&work.flick) / FX32_ONE)', '((f32)(VEC_Mag(&work.flick) / FX32_ONE))'),
}

# Direct native representations of original ARM register operations.
ARM_INLINE_OPERATIONS = {
    'lib/libCPS/src/cps_bignum.c': ('32e9d64dce1461277bab736ae11b05790907d49af90d8ac71d8cf7e118ddebb8', [('asm u64 get48bits_2(const u16 *top) {\n    ldrh r1, [r0]\n    ldrh r0, [r0, #-2]\n    mov r0, r0, lsl #0x10\n    bx lr\n}', 'u64 get48bits_2(const u16 *top) {\n    return ((u64)top[0] << 32) | ((u64)top[-1] << 16);\n}'), ('asm u64 get48bits_3(const u16 *top) {\n    ldrh r1, [r0]\n    ldrh r2, [r0, #-2]\n    ldrh r3, [r0, #-4]\n    orr r0, r3, r2, lsl #16\n    bx lr\n}', 'u64 get48bits_3(const u16 *top) {\n    return ((u64)top[0] << 32) | ((u64)top[-1] << 16) | top[-2];\n}'), ('asm u64 get64bits(const u16 *top) {\n    ldrh r2, [r0]\n    ldrh r3, [r0, #-2]\n    orr r1, r3, r2, lsl #16\n    ldrh r2, [r0, #-4]\n    ldrh r3, [r0, #-6]\n    orr r0, r3, r2, lsl #16\n    bx lr\n}', 'u64 get64bits(const u16 *top) {\n    return ((u64)top[0] << 48) | ((u64)top[-1] << 32) | ((u64)top[-2] << 16) | top[-3];\n}'), ('u32 product = b * a[i] + carry;', 'u32 product = (u32)b * a[i] + carry;'), ('square = a[i] * a[i];', 'square = (u32)a[i] * a[i];')]),
    'lib/NitroWiFi/src/wcm_control.c': ('764aadf1be3bda8a676dd66980180f6cfb016a759e7627a25525c29b85ae0b80', [('asm u32 WcmCountBits(u32 value) {\n    mov r1, r0\n    mov r0, #0\n    mov r3, #1\n@loop:\n    clz r2, r1\n    rsbs r2, r2, #0x1f\n    bcc @done\n    b @clear\n@done:\n    bx lr\n@clear:\n    bic r1, r1, r3, lsl r2\n    add r0, r0, #1\n    b @loop\n}', 'u32 WcmCountBits(u32 value) {\n    return (u32)__builtin_popcount(value);\n}'), ('asm u32 WcmCountLeadingZero(u32 value) {\n    clz r0, r0\n    bx lr\n}', 'u32 WcmCountLeadingZero(u32 value) {\n    return value ? (u32)__builtin_clz(value) : 32;\n}')]),
}

# Bounded explicit soft-float calls: positive exact integers plus 0.5, then truncation.
# Both long-multiply operands originate as s32, so their product fits s64.
COMPILER_BOUNDED_OPERATIONS = {
    'src/application/mailbox_app_sprites.c': ('8e7d22e3947546171281ab3945d1eaec341296e2b938daa5b9f378250a052fa7', [
        # Static icons use the same NCER/NANR pair as Nintendo's mail viewer.
        # Member 4 is NCER geometry, not an animation bank.
        ('data->monIconNarc, GetMonIconCell32KNaix(), FALSE, 0x37F0);',
         'data->monIconNarc, GetMonIconStaticAnimNaix(), FALSE, 0x37F0);', 1),
    ]),
    'src/char_tiles.c': ('54a634a6e2a5442d07c0a6ec86695715f3bae34478f68e00c576097c2d21fd82', [
        ('#include "pokepic.h"', '#include "pokepic.h"\n#include "gf_gfx_loader.h"', 1),
        ('void *pNcgrFile = AllocAndReadWholeNarcMemberByIdPair(narcId, fileId, heapID);',
         'void *pNcgrFile = GfGfxLoader_GetCharData(narcId, fileId, FALSE, &ppCharData, heapID);', 1),
        ('GF_ASSERT(NNS_G2dGetUnpackedCharacterData(pNcgrFile, &ppCharData));',
         'GF_ASSERT(ppCharData != NULL);', 1),
        ('void *pNclrFile = AllocAndReadWholeNarcMemberByIdPair(narcId, fileId, heapID);\n    NNSG2dPaletteData *pPlttData;\n    GF_ASSERT(NNS_G2dGetUnpackedPaletteData(pNclrFile, &pPlttData) == TRUE);',
         'NNSG2dPaletteData *pPlttData = NULL;\n    void *pNclrFile = GfGfxLoader_GetPlttData(narcId, fileId, &pPlttData, heapID);\n    GF_ASSERT(pNclrFile != NULL && pPlttData != NULL);', 1),
        ('static void CharTiles_LoadUnpacked(', 'static void *CharTiles_LoadUnpacked(', 2),
        ('    BOOL result;\n    void *pRaw = AllocAndReadWholeNarcMemberByIdPair(narcId, fileId, heapID);\n    GF_ASSERT(pRaw != NULL);\n    result = NNS_G2dGetUnpackedCharacterData(pRaw, pCharData);\n    GF_ASSERT(pCharData != NULL);\n    GF_ASSERT(result);\n    Heap_Free(pRaw);',
         '    void *pRaw = GfGfxLoader_GetCharData(narcId, fileId, FALSE, pCharData, heapID);\n    GF_ASSERT(pRaw != NULL && *pCharData != NULL);\n    return pRaw;', 1),
        ('    CharTiles_LoadUnpacked(narcId, fileId, heapID, &ppCharData);',
         '    void *owner = CharTiles_LoadUnpacked(narcId, fileId, heapID, &ppCharData);', 1),
        ('    CharTiles_CopyRect(x, y, width, height, ppCharData, dest);',
         '    CharTiles_CopyRect(x, y, width, height, ppCharData, dest);\n    Heap_Free(owner);', 1),
    ]),
    'src/options_app.c': ('547f85c8827a9a733636de8a73e3bd0c226bfb70a589cffe95d5d0e003fd9954', [
        # End callback ownership before releasing its graphics resources. The
        # original two-frame cleanup otherwise calls VBlank on freed BgConfig.
        ('    case 0:\n        GF_DestroyVramTransferManager();',
         '    case 0:\n        Main_SetVBlankIntrCB(NULL, NULL);\n        GF_DestroyVramTransferManager();', 1),
        # The overlay data itself owns heapID; retain it before freeing data.
        ('    OverlayManager_FreeData(manager);\n    Heap_Destroy(data->heapID);',
         '    enum HeapID heapID = data->heapID;\n    OverlayManager_FreeData(manager);\n    Heap_Destroy(heapID);', 1),
    ]),
    'src/heap.c': ('9657a0f8402d578286b681bb19cb7617f0ee13ac922c36177f7dbd4b32aadc28', [
        ('            + totalNumHeaps,\n        4);',
         '            + totalNumHeaps,\n        _Alignof(NNSFndHeapHandle));', 1),
    ]),
    'src/render_window_icons.c': ('8bd441e5829ed3f4ebce219feed4043cd388fb5c141979f1a3b0a54a507bf575', [
        # The original sign frame contains 18 tiles (0x240 bytes), while
        # 0x3C0 includes the unused gap before the graphic at tile +30.
        # Load the decoded extent; the bounded native loader rejects overreads.
        ('baseTile, 0x3C0, FALSE, heapId);',
         'baseTile, 0, FALSE, heapId);', 1),
        ('plttFile = AllocAndReadWholeNarcMemberByIdPair(NARC_a_0_3_6, 1, heapId);\n    NNS_G2dGetUnpackedPaletteData(plttFile, &pltt);',
         'plttFile = GfGfxLoader_GetPlttData(NARC_a_0_3_6, 1, &pltt, heapId);', 1),
    ]),
    'src/touchscreen_list_menu.c': ('66a5c93dbd6febbfc8fb734ee459287a741045d5064f41a1342bd32937d834f1', [
        ('ret->charDataRaw = GfGfxLoader_LoadFromNarc(NARC_data_sbox_gra, NARC_sbox_gra_sbox_gra_NCGR, FALSE, heapID, FALSE);\n    NNS_G2dGetUnpackedBGCharacterData(ret->charDataRaw, &ret->pCharData);',
         'ret->charDataRaw = GfGfxLoader_GetCharData(NARC_data_sbox_gra, NARC_sbox_gra_sbox_gra_NCGR, FALSE, &ret->pCharData, heapID);', 1),
        ('ret->plttDataRaw = GfGfxLoader_LoadFromNarc(NARC_data_sbox_gra, NARC_sbox_gra_sbox_gra_NCLR, FALSE, heapID, FALSE);\n    NNS_G2dGetUnpackedPaletteData(ret->plttDataRaw, &ret->pPlttData);',
         'ret->plttDataRaw = GfGfxLoader_GetPlttData(NARC_data_sbox_gra, NARC_sbox_gra_sbox_gra_NCLR, &ret->pPlttData, heapID);', 1),
    ]),
    'src/field/map_prop_render.c': ('197727ae79acc92e5f4d2e0ba199408a2ed81d9d0ecb3a9195d45af90d5917df', [
        ('    poolList->tail = 0;\n}', '    poolList->tail = 0;\n    return poolList;\n}', 1),
        ('objectMax * 0x5C', 'objectMax * sizeof(*renderObjManager->objectHeap)', 1),
        ('objectMax * 4', 'objectMax * sizeof(*renderObjManager->objects)', 1),
        ('count << 5', 'count * sizeof(*ret->animations)', 2),
        ('count << 2', 'count * sizeof(*ret->freeList)', 1),
        ('((anim->numMapData * 2) + 0x1C) & ~3',
         '(offsetof(NNSG3dAnmObj, mapData) + anim->numMapData * sizeof(u16) + _Alignof(NNSG3dAnmObj) - 1) & ~(_Alignof(NNSG3dAnmObj) - 1)', 1),
    ]),
    # SDK_PORT maps MMIO into native storage. Preserve its full address,
    # matching OS_SetTimerCount, while retaining Nintendo's tick algorithm.
    'src/timer3.c': ('69198a211cfea52a96df5f96323b18709bd1f98425edd272395253066a34cea0', [
        ('*(REGType16 *)((u32)(REG_TM0CNT_L_ADDR + 4 * OS_TIMER_3))',
         'reg_OS_TM3CNT_L', 1),
    ]),
    'src/wifi_plaza/wifi_plaza_instrument.c': ('c1f69200ee45c6815bbefad19bf35249e495e59d5afb780465450628541e1a9f', [('s64 _ll_mul(s64 a, s64 b);', '', 1), ('u32 _fflt(s32 value);', '', 1), ('u32 _fadd(u32 a, u32 b);', '', 1), ('s32 _ffix(u32 value);', '', 1), ('_ll_mul((s64)(s32)(frame > 0 ? (float)(frame << 12) + 0.5f : (float)(frame << 12) - 0.5f), (s64)delta)', '(((s64)(s32)(frame > 0 ? (float)((s32)((u32)frame << 12)) + 0.5f : (float)((s32)((u32)frame << 12)) - 0.5f)) * (s64)delta)', 3), ('    u32 y;\n    u32 x;', '    f32 y;\n    f32 x;', 2), ('_fadd(0x3F000000, _fflt(11 << 14))', '(0.5f + (f32)(11 << 14))', 4), ('_fadd(0x3F000000, _fflt(14 << 12))', '(0.5f + (f32)(14 << 12))', 4), ('_fadd(0x3F000000, _fflt(14 << 14))', '(0.5f + (f32)(14 << 14))', 4), ('_fadd(0x3F000000, _fflt(15 << 14))', '(0.5f + (f32)(15 << 14))', 2), ('_fadd(0x3F000000, _fflt(2 << 12))', '(0.5f + (f32)(2 << 12))', 4), ('_fadd(0x3F000000, _fflt(2 << 14))', '(0.5f + (f32)(2 << 14))', 4), ('_fadd(0x3F000000, _fflt(3 << 16))', '(0.5f + (f32)(3 << 16))', 2), ('_ffix(x)', '((s32)x)', 12), ('_ffix(y)', '((s32)y)', 12), ('tween->duration << 12', '(s32)((u32)tween->duration << 12)', 6)]),
}

# Source-guarded lowering of original ARM compiler arithmetic helpers.
# Preserve low-64-bit multiplication and signed integer-to-f32 conversion.
COMPILER_BOUNDED_OPERATIONS.update({'src/application/footprint_stamp_effects.c': ('aa6a4cadb2188647e22a671363806fcd10f6b29959c0abe6ba08c1b73f852f35', [('_ll_mul((s64)scaleX * 100 / FX32_ONE, length)', '((s64)((u64)((s64)scaleX * 100 / FX32_ONE) * (u64)(s64)length))', 1), ('_ll_mul((s64)scaleY * 100 / FX32_ONE, length)', '((s64)((u64)((s64)scaleY * 100 / FX32_ONE) * (u64)(s64)length))', 1)]), 'src/application/plaza_game_mime_jr_top.c': ('43f55e7919ed4e80da2059e1d8fbbb228b39566fee8993fae72b8a4cfce506cf', [('_f_lltof(sinValue)', '((f32)sinValue)', 2), ('_f_lltof(cosValue)', '((f32)cosValue)', 2)])})

MAIN_NATIVE_SOURCES = ('src/system_card.c', 'src/vs_recorder_menu_app.c', 'src/wireless_manager.c', 'src/comm_wireless.c', 'src/comm_state.c', 'src/party_menu_list_items.c', 'src/party_menu.c', 'src/code_entry.c', 'src/spin_trade_link.c', 'src/save_fashion.c', 'src/screen_fade_effects.c', 'lib/NitroSystem/src/fnd_expheap.c', 'lib/NitroSystem/src/fnd_frameheap.c', 'lib/NitroSystem/src/fnd_heapcommon.c', 'lib/NitroSystem/src/gfd_vram_transfer_manager.c', 'lib/NitroSystem/src/g3d_kernel.c', 'lib/NitroSystem/src/g3d_res_struct_accessor.c', 'lib/NitroSystem/src/g3d_gecom.c', 'lib/NitroSystem/src/g3d_sbc.c', 'lib/NitroSystem/src/g2d_char_canvas_util.c', 'lib/NitroSystem/src/g2d_char_canvas.c', 'lib/NitroSystem/src/g2d_canvas_arrange.c', 'lib/NitroSystem/src/snd_arc_loader_wave.c', 'lib/NitroSystem/src/snd_arc_loader.c', 'lib/NitroSystem/src/snd_heap.c', 'lib/NitroSystem/src/snd_arc.c', 'lib/NitroSystem/src/snd_player.c', 'lib/NitroSystem/src/snd_system.c', 'lib/NitroSystem/src/snd_stream.c')

COMPILER_NATIVE_SOURCES = tuple(COMPILER_BOUNDED_OPERATIONS) + tuple(SINIT_CALLBACKS) + tuple(COMPILER_OPERATIONS) + tuple(ARM_INLINE_OPERATIONS) + (
    "src/application/pokedex/pokedex_main_seq.c", "src/field/weather_manager.c")


# Compatibility edits are a validated first stage, including inputs which need
# no later coordinated or compiler adaptation. Selection must include them.
PRISTINE_COMPAT = json.loads(Path(__file__).parent.joinpath("data/native_pristine_compat.json").read_text())
MAIN_NATIVE_SOURCES += ("src/wireless_status_icon.c",)
MAIN_NATIVE_SOURCES += ("src/pokepic.c",)

MAIN_NATIVE_SOURCES += ("lib/src/spl_draw_ptcl.c",)
MAIN_NATIVE_SOURCES += ('src/pokemon_summary.c',)
MAIN_NATIVE_SOURCES += ('src/pokemon_summary_scene.c',)
MAIN_NATIVE_SOURCES += ('lib/NitroSystem/src/g2d_animation.c',)
MAIN_NATIVE_SOURCES += ('src/font_sprite.c',)
MAIN_NATIVE_SOURCES += tuple(native_network.PINS)
MAIN_NATIVE_SOURCES += ('lib/NitroWiFi/src/wcm.c',)
MAIN_NATIVE_SOURCES += ('src/sound.c',)
MAIN_NATIVE_SOURCES += ('src/sys_task_api.c',)
MAIN_NATIVE_SOURCES += ('src/communication_core.c',)
MAIN_NATIVE_SOURCES += ('lib/NitroSystem/src/g2d_softsprite.c',)
OVERLAY_NATIVE_SOURCES = ("src/global_terminal/global_terminal_socket.c",) + tuple(path for path in LIBC_DECLARATIONS if not path.endswith(".h")) + ("src/wifi_setup/wifi_setup_share.c",) + tuple(QSORT_DECLARATIONS) + ("lib/NitroDWC/src/http_engine_request.c", "src/voice_chat.c", "lib/libVCT/src/vct_packet_buffer.c") + tuple(PRIVATE_FUNCTIONS) + COMPILER_NATIVE_SOURCES
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + tuple(p for p in coordinated.SOURCES if not p.endswith(".h"))))

OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + tuple(p for p in coordinated.HEADER_ROUTES if not p.endswith(".h"))))
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + ("src/application/ball_capsule_editor.c", "src/intro_movie_scene_4.c", "src/overlay_06.c")))
OVERLAY_NATIVE_SOURCES += ('src/battle/battle_hp_bar.c',)
OVERLAY_NATIVE_SOURCES += ('src/battle/battle_controller_opponent.c',)
OVERLAY_NATIVE_SOURCES += ('src/battle/battle_bag_menu.c',)

BATTLE_CALLBACK_HEADERS = (
    'include/battle/battle.h', 'include/battle/trainer_ai.h',
    'include/battle/battle_pokepic_bob.h', 'include/battle/battle_terrain.h',
    'include/battle/battle_022378C0.h',
)

OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + tuple(p for p in PRISTINE_COMPAT if not p.endswith(".h"))))

OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(
    OVERLAY_NATIVE_SOURCES + ('src/battle/battle_system.c',)
))

def native_libc(relative, text):
    for declaration in LIBC_DECLARATIONS[relative]:
        text = drop(text, declaration)
    if relative == "src/lobby/ppw_lobby.cpp":
        text = replace(text, "using std::va_list;", "using ::va_list;")
    headers = '#include <stdio.h>\n#include <string.h>\n'
    if relative == "src/lobby/ppw_lobby.cpp":
        headers += '#include <cstring>\n'
    if relative == "src/lobby/lobby_channel_map_insert_node.cpp":
        # HG_NATIVE_CHANNEL_NODE_ABI_V3
        for old, new in (
            ("    u32 w[3];", "    u32 w[4];"),
            ("    u32 w[6];", "    uintptr_t w[6];"),
        ):
            if text.count(old) != 1:
                raise ValueError("Channel-node layout source drift: " + old)
            text = text.replace(old, new, 1)

        anchor = 'extern "C" void LobbyTree_InsertRebalance(Node *n, Node *root);'
        if text.count(anchor) != 1:
            raise ValueError("Channel-node assertion anchor changed")
        checks = """
static_assert(sizeof(String) == 16, "native string");
static_assert(sizeof(Set) == 24, "native user set");
static_assert(offsetof(Set, root) == 8, "set root");
static_assert(offsetof(Set, first) == 16, "set first");
static_assert(sizeof(Blob) == 48, "native callbacks");
static_assert(offsetof(Value, a) == 16, "enumerated flag");
static_assert(offsetof(Value, set) == 24, "user set");
static_assert(offsetof(Value, b) == 48, "user limit");
static_assert(offsetof(Value, c) == 56, "callbacks");
static_assert(sizeof(Value) == 104, "channel entry");
static_assert(offsetof(Node, value) == 24, "node value");
static_assert(sizeof(Node) == 128, "channel node");
static_assert(offsetof(Tree, root) == 8, "map root");
static_assert(offsetof(Tree, xC) == 24, "map first");
"""
        text = '#include <stddef.h>\n#include <stdint.h>\n' + text
        text = text.replace(anchor, checks + '\n' + anchor, 1)

    return headers + text



POKEWALKER_ABI_INPUTS = {
    "include/application/pokewalker/pokewalker_ir.h": "436e1dd6795cfbf8ecf4b5a65ad81107299c308270ee167800166e3d2836d765",
    "include/application/pokewalker/pokewalker_ir_internal.h": "6a0ec0b5ef36c2d20798b04d86ec1166c83cb56c95fd3824f26dfdd424a77101",
    "src/application/pokewalker/pokewalker_ir_requests.c": "053ab4bdeff6fc289e70c3fdb511f827613c11cd3a97dbbd88dc1908c438bb89",
    "src/application/pokewalker/pokewalker_ir_status.c": "caf8d128e91464e5c48d26d4681a1e3b9ec5ab70c3d98407e15f4b663c7cbc70",
    "lib/include/nitro/card/card_spi_wait_internal.h": "7bc527d7f68f14131ba83db63dd661d33032449ece97658cfff6ef26fa0648bb",
    "lib/NitroSDK/src/card/card_spi_wait.c": "14a2c756126316176209128569cc9f6e5987c8d225068cbcf1c3d14949829a33",
    "lib/NitroSDK/src/card/card_spi_wait_cycles.c": "65d6cf1f16ad44ca93bfb79fe452ef645fe0ed2e0b34ea905fdd198ffdd998b8",
    "lib/NitroSDK/src/card/card_spi_wait_init.c": "2dbdf695362a0c97a30246a56a7109f63e05a96774887678c45e1f8b574c7126"
}


def pokewalker_abi(relative, text, root):
    if hashlib.sha256(text.encode()).hexdigest() != POKEWALKER_ABI_INPUTS[relative]:
        raise ValueError('Pokewalker native ABI source drift: '+relative)
    internal = 'include/application/pokewalker/pokewalker_ir_internal.h'
    requests = 'src/application/pokewalker/pokewalker_ir_requests.c'
    if relative == 'include/application/pokewalker/pokewalker_ir.h':
        return '#include <stdint.h>\n'+replace(text,'void *data, u32 address, int size','void *data, uintptr_t address, int size')
    if relative == internal:
        original_requests=(root/requests).read_text()
        if hashlib.sha256(original_requests.encode()).hexdigest()!=POKEWALKER_ABI_INPUTS[requests]:
            raise ValueError('Pokewalker shared owner changed')
        buffers=span(original_requests,'typedef struct PokewalkerIrWorkBuffers {','} PokewalkerIrWorkBuffers;')
        sync=span(original_requests,'typedef struct PokewalkerIrWorkSync {','} PokewalkerIrWorkSync;')
        progress=span(original_requests,'typedef struct PokewalkerIrWorkProgress {','} PokewalkerIrWorkProgress;')
        transfer=span(text,'typedef struct PokewalkerIrTransfer {','} PokewalkerIrTransfer;')
        # The transfer alias starts one original pointer into the queue. Its
        # opaque prefix is the rest of that same queue, not extra storage.
        transfer=replace(transfer,'u8 unk_00[0x1C];','u8 unk_00[sizeof(OSMessageQueue) - sizeof(void *)];')
        transfer=replace(transfer,'u32 address;', 'uintptr_t address;')
        transfer=replace(transfer,'u32 addressStart;', 'uintptr_t addressStart;')
        old=span(text,'typedef struct PokewalkerIrTransfer {','} PokewalkerIrTransfer;')
        text=replace(text,old,transfer)
        # The full original work view already covers header and buffer owners.
        # Its unk_1C is the one-message array, an OSMessage (native pointer).
        text=replace(text,'u32 unk_1C;','OSMessage messages[1];')
        text=replace(text,'    void *compressedStroll;\n} PokewalkerIrWork;',
                     '    void *compressedStroll;\n    u8 *compressedRecordSizes;\n    u8 *compressedRecords;\n} PokewalkerIrWork;')
        # One canonical mutex/queue/payload allocation replaces separate C
        # declarations whose original aliases span owner boundaries.
        payload=transfer.split('u8 command;',1)[1].split('} PokewalkerIrTransfer;',1)[0]
        payload='    u8 command;'+payload
        sync=sync[:sync.index('    u8 command;')]+payload+'    u16 unk_3E;\n    u8 buffer[0x74];\n} PokewalkerIrWorkSync;'
        text=replace(text,'extern OSMessage gPokewalkerIrBuffers[];',
                     'extern PokewalkerIrWorkBuffers gPokewalkerIrBuffers;')
        text=replace(text,'extern OSMutex gPokewalkerIrSync;',
                     'extern PokewalkerIrWorkSync gPokewalkerIrSync;\nextern PokewalkerIrWorkProgress gPokewalkerIrProgress;')
        text=replace(text,'extern PokewalkerIrWork gPokewalkerIrWork;',
                     buffers+'\n'+sync+'\n'+progress+'\nextern PokewalkerIrWork gPokewalkerIrWork;')
        return '#include <stdint.h>\n'+text
    if relative == requests:
        text=replace(text,'#include "application/pokewalker/pokewalker_ir.h"',
                     '#include "application/pokewalker/pokewalker_ir_internal.h"')
        text=replace(text,span(text,'typedef struct PokewalkerIrWorkHeader {','PokewalkerIrWorkProgress gPokewalkerIrProgress;'),
                     'PokewalkerIrWork gPokewalkerIrWork;\nPokewalkerIrWorkSync gPokewalkerIrSync;')
        text=text.replace('gPokewalkerIrBuffers.', 'gPokewalkerIrWork.').replace('gPokewalkerIrProgress.', 'gPokewalkerIrSync.')
        text=replace(text,'gPokewalkerIrWork.status = status;', 'gPokewalkerIrWork.status = (PokewalkerIrStatus *)status;',count=2)
        text=replace(text,'gPokewalkerIrWork.blocks = blocks;', 'gPokewalkerIrWork.blocks = (PokewalkerIrBlocks *)blocks;',count=2)
        text += pokewalker_aliases(root)
        return text
    if relative.endswith('/pokewalker_ir_status.c'):
        return text.replace('gPokewalkerIrTransfer.', 'gPokewalkerIrSync.')
    if relative.endswith('/card_spi_wait_internal.h'):
        # Materialize the original interior alias as an actual C subobject,
        # so optimized native code never accesses incompatible global views.
        first=text.index('    u32 active;      //')
        last=text.index('    u32 unk_10;',first)+len('    u32 unk_10;')
        return text[:first]+'    CardSpiTransfer transfer;'+text[last:]
    if relative.endswith('/card_spi_wait_init.c'):
        text=replace(text,'    u32 active;', '    _Alignas(8) u32 active;')
        text=replace(text,'extern CardSpiWaitHead gCardSpiWait;', 'extern CardSpiWait gCardSpiWait;')
        text=replace(text,'gCardSpiWait.active', 'gCardSpiWait.transfer.active')
        return text+'\n_Static_assert(__builtin_offsetof(CardSpiWaitHead,active) == __builtin_offsetof(CardSpiWait,transfer.active), "shared SPI head");\n'
    if relative.endswith('/card_spi_wait.c'):
        # Lvalue macros preserve the original read/write and polling order.
        # With no physical cartridge transport, the accessor terminates before
        # dereferencing an unmapped DS address or returning invented status.
        text=replace(text,'#pragma force_active on', '#include \"card_spi_host.h\"\n#pragma force_active on')
        text=text.replace('gCardSpiWait.input','gCardSpiWait.transfer.input').replace('gCardSpiWait.output','gCardSpiWait.transfer.output')
        return text.replace('&gCardSpiTransfer','&gCardSpiWait.transfer')
    return text


def pokewalker_aliases(root):
    alias_map=root/'src/application/pokewalker/pokewalker_ir_requests.alias-map.json'
    if hashlib.sha256(alias_map.read_bytes()).hexdigest() != '7ac91219180952f182d6be01bae10ad1e5de9dca68a4504020da05007148a766':
        raise ValueError('Pokewalker original shared-storage aliases changed')
    internal=(root/'include/application/pokewalker/pokewalker_ir_internal.h').read_text()
    transfer=span(internal,'typedef struct PokewalkerIrTransfer {','} PokewalkerIrTransfer;')
    fields=re.findall(r'\b(?:u8|u16|u32)\s*\*?\s*(\w+)\s*(?:;|\[)',transfer)
    fields=[f for f in fields if f!='unk_00']
    aliases={
        'gPokewalkerIrBuffers':('gPokewalkerIrWork','__builtin_offsetof(PokewalkerIrWork,messages)'),
        'gPokewalkerIrImageSizes':('gPokewalkerIrWork','__builtin_offsetof(PokewalkerIrWork,compressedImageSizes)'),
        'gPokewalkerIrStrollSizes':('gPokewalkerIrWork','__builtin_offsetof(PokewalkerIrWork,compressedStrollSizes)'),
        'gPokewalkerIrMessageQueue':('gPokewalkerIrSync','__builtin_offsetof(PokewalkerIrWorkSync,queue)'),
        'gPokewalkerIrTransfer':('gPokewalkerIrSync','__builtin_offsetof(PokewalkerIrWorkSync,queue)+sizeof(void*)'),
        'gPokewalkerIrProgress':('gPokewalkerIrSync','__builtin_offsetof(PokewalkerIrWorkSync,totalChunks)'),
        'gPokewalkerIrSendBuffer':('gPokewalkerIrSync','__builtin_offsetof(PokewalkerIrWorkSync,buffer)'),
    }
    out='\n__attribute__((used)) static void hg_pokewalker_storage_aliases(void) {\n'
    for name,(owner,offset) in aliases.items():
        out+='    __asm__ volatile(".globl _'+name+'\\n.set _'+name+',_'+owner+'+%c0" : : "i"('+offset+'));\n'
    out+='}\n'
    def assertion(expr):return '_Static_assert('+expr+', "Pokewalker shared storage ABI");\n'
    requests=(root/'src/application/pokewalker/pokewalker_ir_requests.c').read_text()
    buffers=span(requests,'typedef struct PokewalkerIrWorkBuffers {','} PokewalkerIrWorkBuffers;')
    names=re.findall(r'\b(?:OSMessage|PokewalkerIrIdentity|void|u8|u64)\s*\*?\s*(\w+)\s*(?:;|\[)',buffers)
    for field in names:
        out+=assertion('__builtin_offsetof(PokewalkerIrWork,'+field+') == __builtin_offsetof(PokewalkerIrWork,messages)+__builtin_offsetof(PokewalkerIrWorkBuffers,'+field+')')
    for field in fields:
        out+=assertion('__builtin_offsetof(PokewalkerIrWorkSync,'+field+') == __builtin_offsetof(PokewalkerIrWorkSync,queue)+sizeof(void*)+__builtin_offsetof(PokewalkerIrTransfer,'+field+')')
    for field in ['totalChunks','totalChunk','totalSize','unk_3E','buffer']:
        out+=assertion('__builtin_offsetof(PokewalkerIrWorkSync,'+field+') == __builtin_offsetof(PokewalkerIrWorkSync,totalChunks)+__builtin_offsetof(PokewalkerIrWorkProgress,'+field+')')
    out+=assertion('sizeof(((PokewalkerIrTransfer*)0)->address) == sizeof(void*)')
    out+=assertion('sizeof(PokewalkerIrPacket) == 8')
    return out


OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + (
    'src/application/pokewalker/pokewalker_ir_requests.c',
    'src/application/pokewalker/pokewalker_ir_status.c',
)))


OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + ("lib/libVCT/src/vct_audio.c", "lib/libVCT/src/vct_fir.c", "lib/libVCT/src/vct_vad.c",)))
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + tuple(DWC_NATIVE_EXTENTS)))
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + ('src/application/main_menu/mystery_gift_wfc.c',)))
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + DWC_ABI_SOURCES))
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(OVERLAY_NATIVE_SOURCES + (
    'src/application/main_menu/main_menu_shared.c',
    'src/application/main_menu/main_menu.c',
    'src/application/main_menu/mystery_gift_app.c',
    'src/application/main_menu/mystery_gift_beacon.c',
    'src/application/main_menu/agb_cartridge.c',
)))


# BEGIN REVIEWED OVY_0 COMMUNICATIONS SOURCE REGISTRATION
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(
    OVERLAY_NATIVE_SOURCES + (
        'lib/NitroDWC/src/available_check_poll.c',
        'lib/NitroDWC/src/friend_callback.c',
        'lib/NitroDWC/src/friend_list.c',
        'lib/NitroDWC/src/gt_buffer.c',
        'lib/NitroDWC/src/match_sync.c',
        'lib/NitroDWC/src/sb_query_engine.c',
        'src/voice_chat_conference.c',
    )
))
# END REVIEWED OVY_0 COMMUNICATIONS SOURCE REGISTRATION

def adapt_vct_fir_hw(text):
    text = replace_regex_native(
        text,
        r"reg_CP_DIVCNT = 1;\s*"
        r"\*\(s64 \*\)REG_DIV_NUMER_ADDR = energy;\s*"
        r"\*\(s64 \*\)REG_DIV_DENOM_ADDR = bytes;\s*"
        r"while \(reg_CP_DIVCNT & 0x8000\)\s*\{\s*\}\s*"
        r"return reg_CP_DIV_RESULT_L;",
        "return hg_vct_div64_32(energy, bytes);"
    )
    text = replace_regex_native(
        text,
        r"reg_CP_DIVCNT = 1;\s*"
        r"\*\(s64 \*\)REG_DIV_NUMER_ADDR = energy;\s*"
        r"\*\(s64 \*\)REG_DIV_DENOM_ADDR = length;\s*"
        r"while \(reg_CP_DIVCNT & 0x8000\)\s*\{\s*\}\s*"
        r"\{\s*u32 avg = reg_CP_DIV_RESULT_L;\s*"
        r"reg_CP_SQRTCNT = 0;\s*"
        r"reg_CP_SQRT_PARAM_L = avg;\s*\}\s*"
        r"while \(reg_CP_SQRTCNT & 0x8000\)\s*\{\s*\}\s*"
        r"root = reg_CP_SQRT_RESULT;",
        "root = hg_vct_isqrt32(hg_vct_div64_32(energy, length));"
    )
    return text

def adapt_vct_vad_hw(text):
    pattern = (
        r"reg_CP_SQRTCNT = 0;\s*"
        r"reg_CP_SQRT_PARAM_L = ([^;]+);\s*"
        r"while \(reg_CP_SQRTCNT & 0x8000\)\s*\{\s*\}\s*"
        r"(return|r =)\s*reg_CP_SQRT_RESULT;"
    )
    def substitute(m):
        expr, op = m.group(1), m.group(2)
        return ("return " if op == "return" else "r = ") + (
            f"hg_vct_isqrt32({expr});"
        )
    return replace_regex_native(text, pattern, substitute, 2)

def replace_regex_native(text, pattern, replacement, expected=1):
    result, count = re.subn(pattern, replacement, text, flags=re.M)
    if count != expected:
        raise ValueError(
            f"VCT hardware contract changed: {pattern[:75]}: {count}"
        )
    return result

def adapt_battle_background_vram(text):
    # libntr's existing, renderer-visible VRAM storage.
    # Never allocate another VRAM buffer or truncate native pointers.
    text = replace(
        text,
        'MIi_CpuCopy32((void *)0x6010000, (u32 *)battleSystem->bgTiles, 0x10000);',
        'MIi_CpuCopy32(s_HW_BG_VRAM + 0x10000, (u32 *)battleSystem->bgTiles, 0x10000);',
    )
    text = replace(
        text,
        'vram = (u8 *)0x6400000;',
        'vram = s_HW_OBJ_VRAM;',
        count=2,
    )
    return 'extern u8 s_HW_BG_VRAM[0x80000];\nextern u8 s_HW_OBJ_VRAM[0x40000];\n' + text



def hg_unique_profile_helpers(text):
    # HG_PPW_PROFILE_ODR_V1
    # Isolate the original C++ helpers from unrelated global Map/It
    # definitions. Do not change the exported C function or algorithm.
    import re as _re

    declarations = (
        "struct Map {",
        "struct Tree {",
        "struct Node {",
        "struct It {",
        "struct Value {",
        "struct Pred {",
        "struct Holder {",
    )
    for declaration in declarations:
        if text.count(declaration) != 1:
            raise ValueError("Profile helper declaration changed: " + declaration)

    names = (
        "Map", "Tree", "Node", "It", "Value",
        "Pred", "Holder", "Pmf", "FindIfNot",
    )
    for name in names:
        text, count = _re.subn(
            r"\b" + name + r"\b",
            "HG_PPWProfile_" + name,
            text,
        )
        if not count:
            raise ValueError("Missing profile helper: " + name)

    anchor = (
        'extern "C" BOOL PPWLobbyPlayers_AllHaveProfiles('
        'HG_PPWProfile_Map *m);'
    )
    if text.count(anchor) != 1:
        raise ValueError("Exported player readiness declaration changed")

    checks = """
static_assert(sizeof(HG_PPWProfile_It) == 8, "iterator width");
static_assert(sizeof(HG_PPWProfile_Node) == 32, "node width");
static_assert(offsetof(HG_PPWProfile_Node, value) == 24, "player pointer");
static_assert(offsetof(HG_PPWProfile_Tree, header) == 8, "tree header");
static_assert(offsetof(HG_PPWProfile_Map, tree) == 8, "map tree");
static_assert(sizeof(HG_PPWProfile_Pmf) == 16, "member pointer ABI");
"""
    return (
        "#include <stddef.h>\n"
        + text.replace(anchor, checks + "\n" + anchor, 1)
    )


def _adapt(relative, text, root):
    if relative == "src/lobby/ppw_lobby_players_all_have_profiles.cpp":
        return hg_unique_profile_helpers(text)


    if relative == "src/stats_upload.c":
        text = native_libc(relative, text)
        anchor = '#include "dwc/stats_upload_internal.h"'
        assert text.count(anchor) == 1

        return text.replace(
            anchor,
            "#define gStatsUploadServer HG_NativeStatsUploadServer\n"
            "#define gStatsUpload HG_NativeStatsUpload\n"
            + anchor + "\n\n"
            "char *HG_NativeStatsUploadServer = NULL;\n"
            "StatsUpload HG_NativeStatsUpload = { .state = STATS_UPLOAD_STOPPED };\n"
            "#define gStatsUploadGameName (HG_NativeStatsUpload.gameName)\n"
            "#define gStatsUploadSecretKey (HG_NativeStatsUpload.secretKey)\n"
        )



    if relative == 'lib/NitroSystem/src/g2d_animation.c':
        return text

    if str(relative) == "src/lobby/ppw_lobby_players_set_self.cpp":
        return r"""
#include <string.h>
#include <nitro/types.h>
extern "C" {
#include <nitro/rtc.h>
}
#include "ppw_lobby_work.h"
#include "lobby_cpp_types.h"

extern "C" void DWC_GetDateTime(RTCDate *, RTCTime *);
extern "C" char gPPWLobbyPlayerVtable[];
extern "C" void LobbyCharVector_AssignIterRange(
    LobbyCharVector *, ByteIterator, ByteIterator);

extern "C" void PPWLobbyPlayers_SetSelf(
    PPWLobbyPlayers *players, int id, const u8 *data, u32 len)
{
    PPWLobbyPlayer &self = players->self;
    self.vtable = reinterpret_cast<const PPWLobbyPlayerVtable *>(gPPWLobbyPlayerVtable);

    RTCDate date;
    RTCTime time;
    DWC_GetDateTime(&date, &time);

    self.systemProfile.channel = PPW_LOBBY_CHANNEL_KIND_INVALID;
    self.systemProfile.time.seconds =
        RTC_ConvertDateTimeToSecond(&date, &time);
    self.systemProfile.unk_0C = 0;
    self.systemProfileChanged = TRUE;

    self.id = id;
    self.state = static_cast<PPWLobbyPlayerState>(0);
    self.systemProfileReceived = TRUE;

    const bool changed =
        self.userProfile.size != len ||
        (len != 0 &&
         memcmp(self.userProfile.data, data, len) != 0);

    if (changed) {
        LobbyCharVector_AssignIterRange(
            &self.userProfile,
            ByteIterator(data),
            ByteIterator(data + len));
        self.userProfileChanged = TRUE;
    }

    self.userProfileReceived = TRUE;
    self.entered = TRUE;
}
"""

    if relative in native_network.PINS:
        return native_network.adapt(relative, text)
    if relative == 'lib/NitroWiFi/src/wcm.c':
        return text  # Guarded host-attachment phase boundary is applied below.
    if relative == 'src/battle/battle_system.c':
        return adapt_battle_background_vram(text)
    # HG_NATIVE_SUMMARY_SWAP_COMMAND
    if relative == 'src/pokemon_summary_scene.c':
        if hashlib.sha256(text.encode()).hexdigest() != '48f628b32499d882874c2ad707b0ffd57958f5737e9d9db1ef0b9ea058383c59':
            raise ValueError("Original summary scene source drift")
        text = replace(text, '*(vu32 *)0x04000540 = 1;', 'G3_SwapBuffers(GX_SORTMODE_MANUAL, GX_BUFFERMODE_Z);', count=1)
        return text

    if relative == 'lib/src/spl_draw_ptcl.c':
        if hashlib.sha256(text.encode()).hexdigest() != '751714974580317bbf57a9df491b5f531ed50adea59fa4bec580f44042ed8c5d':
            raise ValueError('Original SPL GX port source changed')
        # Repeated stores to a DS matrix port are one three-word command.
        for register,opcode,count in [('MTX_SCALE','MTX_SCALE',1),('MTX_TRANS','MTX_TRANS',8)]:
            pattern=(r'reg_G3_'+register+r' = ([^;]+);\s*reg_G3_'+register+
                     r' = ([^;]+);\s*reg_G3_'+register+r' = ([^;]+);')
            text=replace_regex_native(text,pattern,
                lambda m:'G3_Direct3(G3OP_'+opcode+', '+', '.join(m.groups())+');',count)
        for register,opcode,count in [('TEXCOORD','TEXCOORD',1),('VTX_10','VTX_10',1),
                ('BEGIN_VTXS','BEGIN',2),('POLYGON_ATTR','POLYGON_ATTR',8),('COLOR','COLOR',8)]:
            text=replace_regex_native(text,r'\breg_G3_'+register+r' = ([^;]+);',
                lambda m:'G3_Direct1(G3OP_'+opcode+', '+m[1]+');',count)
        for register,opcode,count in [('END_VTXS','END',2),('MTX_IDENTITY','MTX_IDENTITY',12)]:
            text=replace(text,'reg_G3_'+register+' = 0;','G3_Direct0(G3OP_'+opcode+');',count)
        return text
    if relative in ("lib/NitroSystem/src/g3d_gecom.c", "lib/NitroSystem/src/g3d_sbc.c"):
        # Lower C lvalue writes to the same native GX ports as SDK inline calls.
        # Command values, ordering, buffering and Nintendo's draw logic remain.
        pins={"g3d_gecom.c":"624cb68e415d5fba7e83fcf5dfd1decd6eb96bb62bd832dfe668388a5019bbff",
              "g3d_sbc.c":"93d2168671ec3d66d162e795415b4f299fce2921ec95a0b80de5724b38baedd3"}
        name=Path(relative).name
        if hashlib.sha256(text.encode()).hexdigest()!=pins[name]:
            raise ValueError("Original GX port write source changed: "+relative)
        if relative in coordinated.SOURCES:
            text=coordinated.adapt(relative,text)
        expected=([1,2,1,1,1,0,0] if name=="g3d_gecom.c" else [11,8,1,2,0,2,2])
        for register,call,count in zip(
                ("G3X_GXFIFO","G3_MTX_MODE","G3_MTX_PUSH","G3_MTX_IDENTITY","G3_MTX_POP","G3_MTX_STORE","G3_MTX_RESTORE"),
                ("G3Native_FifoWrite","G3_MtxMode","G3_PushMtx","G3_Identity","G3_PopMtx","G3_StoreMtx","G3_RestoreMtx"),expected):
            def lower(match):
                value=match[1]
                if register in ("G3_MTX_PUSH","G3_MTX_IDENTITY"):
                    if value.strip()!="0":raise ValueError("Changed parameterless GX command")
                    value=""
                return call+"("+value+");"
            text,n=re.subn(r"\breg_"+register+r"\s*=\s*([^;]+);",lower,text)
            if n!=count:raise ValueError("GX port write count changed: "+register)
        return '#include <simulator/g3_handler.h>\n'+text

    if relative == "lib/NitroSystem/src/g3d_res_struct_accessor.c":
        old="(u32)pNode"
        if text.count(old) != 2:
            raise ValueError("Original G3D Patricia child address changed")
        return '#include <stdint.h>\n' + text.replace(old,"(uintptr_t)pNode")

    if relative == 'lib/NitroDWC/asm/dwc_lib_data.s':
        from native_assembly_data import emit_reviewed
        return emit_reviewed(dwc_status_string_blocks(root, text))
    if relative == 'src/application/main_menu/mystery_gift_wfc.c':
        # Both identifier arguments are unused in the original implementation.
        # Match DWC_SetMemFunc's actual native callback types, including the
        # ignored alignment/free-size arguments formerly passed in ARM registers.
        for old, new in (
            ('void DWC_SetMemFunc(void *(*alloc)(void *, u32), void (*free)(void *, void *));',
             'void DWC_SetMemFunc(void *(*alloc)(int, u32, int), void (*free)(int, void *, u32));'),
            ('MysteryGiftWfc_Alloc(void *unused, u32 size)',
             'MysteryGiftWfc_Alloc(int unused, u32 size, int alignment)'),
            ('MysteryGiftWfc_Free(void *unused, void *ptr)',
             'MysteryGiftWfc_Free(int unused, void *ptr, u32 size)'),
            ('    u32 result;', '    uintptr_t result;'),
            ('result = ((u32)raw + 32) & ~31u;',
             'result = ((uintptr_t)raw + 32) & ~(uintptr_t)31;'),
            ('*(void **)(result - 4) = raw;', '((void **)result)[-1] = raw;'),
        ):
            text = replace(text, old, new)
        return '#include <stdint.h>\n' + text
    if relative in DWC_NATIVE_EXTENTS:
        if relative in coordinated.SOURCES:
            text = coordinated.adapt(relative, text)
        for old, new in DWC_NATIVE_EXTENTS[relative]:
            text = replace(text, old, new)
        if relative in LIBC_DECLARATIONS:
            text = native_libc(relative, text)
        return text
    if relative in POKEWALKER_ABI_INPUTS:
        return pokewalker_abi(relative,text,root)
    if relative == "src/application/ball_capsule_editor.c":
        text = replace(
            text,
            "(int)gBallCapsuleEditorMenuItems[items[i]].func",
            "(items[i] + 1)"
        )
        text = replace(
            text,
            "if (((BOOL(*)(BallCapsuleEditor *))input)(editor) != TRUE) {",
            "if (input < 1 || input > BALL_CAPSULE_MENU_ITEM_SWITCH + 1) {\n"
            "                    GF_ASSERT(FALSE);\n"
            "                    break;\n"
            "                }\n"
            "                if (gBallCapsuleEditorMenuItems[input - 1].func(editor) != TRUE) {"
        )
        return text
    if relative == 'src/global_terminal/global_terminal_socket.c':
        if hashlib.sha256(text.encode()).hexdigest() != '44b9c84bdab9bfda06590b4cb9d91074a25691bacf779c1c84a3e10484183cf8':
            raise ValueError('Global Terminal socket ABI source drift')
        anchor = '} GlobalTerminalSocketSettings;'
        checks = r"""
#include <stddef.h>
_Static_assert(sizeof(GlobalTerminalSocket) == 0x280 && _Alignof(GlobalTerminalSocket) == 8, "native socket backing extent");
_Static_assert(offsetof(GlobalTerminalSocket, host) == 0x140, "hostname alias");
_Static_assert(offsetof(GlobalTerminalSocket, unk_200) == 0x200, "settings alias");
_Static_assert(offsetof(GlobalTerminalSocket, port) == 0x240 && offsetof(GlobalTerminalSocketSettings, port) == 0x40, "shared port alias");
_Static_assert(sizeof(GlobalTerminalSocketSettings) == 0x42, "settings is a view, not its assembly reservation");
_Static_assert(sizeof(OSThread) == 0x1a8 && _Alignof(OSThread) == 8, "socket thread native ABI");
_Static_assert(sizeof(OSMutex) == 0x38 && _Alignof(OSMutex) == 8, "socket mutex native ABI");
"""
        text = replace(text, anchor, anchor + checks)
        # The original four-byte opaque host-entry field represents addrType +
        # length, not a native pointer. Use the genuine SDK's canonical ABI.
        for name, native in [('GlobalTerminalSocketAddress', 'SocAddress'),
                             ('GlobalTerminalSocketInAddr', 'SocInAddr'),
                             ('GlobalTerminalSocketHostEntry', 'SocHostEnt')]:
            block = span(text, 'typedef struct ' + name + ' {', '} ' + name + ';')
            text = replace(text, block, 'typedef ' + native + ' ' + name + ';')
        text = replace(text, 'typedef SocHostEnt GlobalTerminalSocketHostEntry;',
            'typedef SocHostEnt GlobalTerminalSocketHostEntry;\n'
            '_Static_assert(sizeof(SocHostEnt) == 32 && offsetof(SocHostEnt, addrList) == 24, "native SDK host-entry ABI");\n'
            '_Static_assert(sizeof(SocAddress) == 8 && offsetof(SocAddress, ip) == 4, "fixed IPv4 address ABI");\n'
            '_Static_assert(sizeof(SocInAddr) == 4, "fixed IPv4 scalar ABI");')
        prototypes = span(text, 'GlobalTerminalSocketHostEntry *SOC_GetHostByName(char *name);',
                          'int SOC_Close(int socket);')
        text = drop(text, prototypes)
        text = replace(text, '**entry->addresses', '*(const u32 *)entry->addrList[0]')
        text = replace(text, 'address.address = sGlobalTerminalSocket.address;',
                       'address.ip = sGlobalTerminalSocket.address;')
        text = replace(text, 'SOC_Connect(sGlobalTerminalSocket.socket, &address)',
                       'SOC_Connect(sGlobalTerminalSocket.socket, &address, sizeof(address))')
        return '#include <nitrowifi/socl_internal.h>\n' + text

    if relative in coordinated.SOURCES:
        text = coordinated.adapt(relative, text)
        if relative in LIBC_DECLARATIONS:
            text = native_libc(relative, text)
        return text
    if relative == "src/application/pokedex/pokedex_main_seq.c":
        if (text.count("static int PokedexApp_MainSeq_62(PokedexAppData *pokedexApp);") != 1
                or text.count("[POKEDEXAPP_MAINSEQ_62] = PokedexApp_MainSeq_62,") != 1):
            raise ValueError("Pokedex sequence callback contract changed")
        return replace(text, "\nPokedexApp_MainSeq_62(PokedexAppData *pokedexApp) {",
                       "\nstatic int PokedexApp_MainSeq_62(PokedexAppData *pokedexApp) {")
    if relative == "src/field/weather_manager.c":
        # Current original source already has typed tables and pointer views.
        if hashlib.sha256(text.encode()).hexdigest() == "e3c88c91e60e30b637d67968e19dfa6f762eaa0af6ebd2a519bed48e32c768c4":
            return text
        original = span(text, "static const sSnowFallSpeeds[]", "\nstatic void Snow_UpdateFlake(WeatherObject *object) {")
        # The final delimiter belongs to the following function, not the block.
        block = original.removesuffix("\nstatic void Snow_UpdateFlake(WeatherObject *object) {")
        if hashlib.sha256(block.encode()).hexdigest() != "2b3e262ffdeac5f0ae1683fb054ee05715acb824ab0a3f155f63509a86c6c604":
            raise ValueError("Snow table declarations or uses changed")
        for table in ("sSnowFallSpeeds", "sSnowSlowdownIntervals"):
            text = replace(text, "static const " + table + "[]", "static const int " + table + "[]")
        for local, table in (("table0", "sSnowSlowdownIntervals"), ("table1", "sSnowFallSpeeds")):
            text = replace(text, local + " = " + table + ";",
                           "memcpy(" + local + ", " + table + ", sizeof(" + local + "));")
        return "#include <string.h>\n" + text
    if relative in PRIVATE_FUNCTIONS or any(relative == entry[0] for entry in PRIVATE_FUNCTIONS.values()):
        return private_declarations(relative, text)
    if relative == "lib/NitroDWC/src/http_engine_request.c":
        # The sole in-tree caller passes 8. Do not silently extend the native
        # signed-length boundary to arbitrary u32 values if the source changes.
        call = "found = NdEngine_StrNCmp(body + start, sStr_returncd_4, 8) == 0;"
        wrapper = "int NdEngine_StrNCmp(const char *a, const char *b, u32 n) {\n    return STD_CompareNString(a, b, n);\n}"
        prototype = "int NdEngine_StrNCmp(const char *a, const char *b, u32 n);"
        if (text.count("NdEngine_StrNCmp(") != 3 or text.count(call) != 1
                or text.count(wrapper) != 1 or text.count(prototype) != 1):
            raise ValueError("HTTP comparison length contract changed")
        return replace(text, "extern int STD_CompareNString(const char *a, const char *b, u32 n);",
                       "#include <nitro/std/string.h>")
    if relative == "lib/libVCT/src/vct_fir.c":
        return '\n#include <stdint.h>\n\nstatic uint32_t hg_vct_isqrt32(uint32_t n) {\n    uint32_t r = 0, bit = UINT32_C(1) << 30;\n    while (bit > n) bit >>= 2;\n    while (bit) {\n        if (n >= r + bit) {\n            n -= r + bit;\n            r = (r >> 1) + bit;\n        } else {\n            r >>= 1;\n        }\n        bit >>= 2;\n    }\n    return r;\n}\n\n\nstatic uint32_t hg_vct_div64_32(int64_t numerator, int32_t denominator) {\n    return (uint32_t)(numerator / denominator);\n}\n\n' + adapt_vct_fir_hw(text)
    if relative == "lib/libVCT/src/vct_vad.c":
        return '\n#include <stdint.h>\n\nstatic uint32_t hg_vct_isqrt32(uint32_t n) {\n    uint32_t r = 0, bit = UINT32_C(1) << 30;\n    while (bit > n) bit >>= 2;\n    while (bit) {\n        if (n >= r + bit) {\n            n -= r + bit;\n            r = (r >> 1) + bit;\n        } else {\n            r >>= 1;\n        }\n        bit >>= 2;\n    }\n    return r;\n}\n\n' + adapt_vct_vad_hw(text)
    if relative == "lib/libVCT/src/vct_audio.c":
        text = replace(text, '    reg_CP_SQRTCNT = 0;\n    reg_CP_SQRT_PARAM_L = power;\n    while (reg_CP_SQRTCNT & 0x8000) {}\n    root = reg_CP_SQRT_RESULT;', '    root = hg_vct_isqrt32(power);')
        text = '#include <stdint.h>\nstatic uint32_t hg_vct_isqrt32(uint32_t n) {\n    uint32_t r = 0, bit = UINT32_C(1) << 30;\n    while (bit > n) bit >>= 2;\n    while (bit) {\n        if (n >= r + bit) {\n            n -= r + bit;\n            r = (r >> 1) + bit;\n        } else r >>= 1;\n        bit >>= 2;\n    }\n    return r;\n}\n' + text

        return text + '\nu32 hg_vct_audio_flag(void) { return sAudioFlag; }\nu32 hg_vct_audio_sessions(void) { return sAudioSessions; }\nu32 hg_vct_audio_packet_size(void) { return sAudioPacketSize; }\n'
    if relative == "lib/libVCT/src/vct_audio_send.c":
        # Current original VCT source owns send state in vct_audio.c.
        # Retain the legacy adapter for its independently guarded form.
        if hashlib.sha256(text.encode()).hexdigest() == "a4cfa3c93dd3189ccbc75dc9c8fa14ec28849139f999ee7900ab16c91e09ad9d":
            return ('#include "vct/vct_audio_internal.h"\n' +
                    replace(text, 'asm { clz x, x }',
                            'x = x == 0 ? 32u : (u32)__builtin_clz(x);'))
        text = replace(
            text,
            "asm { clz x, x }",
            "x = x == 0 ? 32u : (u32)__builtin_clz(x);"
        )
        begin = "// View of the audio TU's pooled .bss"
        end_marker = "extern AudioPool _021D6040;"
        if text.count(begin) != 1 or text.count(end_marker) != 1:
            raise ValueError("Original AudioPool declaration drift")
        a = text.index(begin)
        b = text.index(end_marker) + len(end_marker)
        declarations = (
            '#include "vct/vct_audio_internal.h"\n'
            "extern u32 hg_vct_audio_flag(void);\n"
            "extern u32 hg_vct_audio_sessions(void);\n"
            "extern u32 hg_vct_audio_packet_size(void);\n"
        )
        text = text[:a] + declarations + text[b:]
        if text.count('_021D6040.unk_18') != 1:
            raise ValueError("VCT access drift: _021D6040.unk_18")
        text = text.replace('_021D6040.unk_18', 'hg_vct_audio_flag()')
        if text.count('_021D6040.unk_20') != 1:
            raise ValueError("VCT access drift: _021D6040.unk_20")
        text = text.replace('_021D6040.unk_20', 'hg_vct_audio_sessions()')
        if text.count('_021D6040.packetSize') != 1:
            raise ValueError("VCT access drift: _021D6040.packetSize")
        text = text.replace('_021D6040.packetSize', 'hg_vct_audio_packet_size()')
        if text.count('_021D6040.sendRead') != 1:
            raise ValueError("VCT access drift: _021D6040.sendRead")
        text = text.replace('_021D6040.sendRead', 'sSendInfo.read')
        if text.count('_021D6040.sendPacket') != 4:
            raise ValueError("VCT access drift: _021D6040.sendPacket")
        text = text.replace('_021D6040.sendPacket', 'sSendInfo.packet')
        if text.count('_021D6040.sendMask') != 4:
            raise ValueError("VCT access drift: _021D6040.sendMask")
        text = text.replace('_021D6040.sendMask', 'sSendInfo.mask')
        if text.count('_021D6040.sendSlot') != 2:
            raise ValueError("VCT access drift: _021D6040.sendSlot")
        text = text.replace('_021D6040.sendSlot', 'sSendInfo.balanceIndex')
        if text.count('_021D6040.sendBalance') != 1:
            raise ValueError("VCT access drift: _021D6040.sendBalance")
        text = text.replace('_021D6040.sendBalance', 'sSendInfo.balance')
        if "_021D6040." in text:
            raise ValueError("Unmapped AudioPool field")
        return text
    if relative == "lib/libVCT/src/vct_packet_buffer.c":
        # ARM64 physical slot geometry; retain the original algorithm.
        for old, new in (
            ('count * sizeof(PacketBuffer)', 'count * HG_VCT_NATIVE_SLOT_SIZE'),
            ('current->next = base + index;', 'current->next = (PacketBuffer *)((u8 *)base + index * HG_VCT_NATIVE_SLOT_SIZE);'),
            ('offset += sizeof(PacketBuffer);', 'offset += HG_VCT_NATIVE_SLOT_SIZE;'),
            ('gVctPacketBuffers[1][count - 1].next = NULL;', '((PacketBuffer *)((u8 *)gVctPacketBuffers[1] + (count - 1) * HG_VCT_NATIVE_SLOT_SIZE))->next = NULL;'),
            ('u32 count = bytes / sizeof(PacketBuffer);', 'u32 count = bytes / HG_VCT_NATIVE_SLOT_SIZE;'),
            ('if ((u32)buffer & 31)', 'if ((uintptr_t)buffer & 31)'),
        ):
            text = replace(text, old, new)
        return '#include <stdint.h>\n#include <vct/vct_ssp_internal.h>\n#include <vct/vct_audio_internal.h>\n#define HG_VCT_NATIVE_SLOT_SIZE ((sizeof(AudioPacket) > sizeof(PacketBuffer)) ? sizeof(AudioPacket) : sizeof(PacketBuffer))\n' + text

    if relative == "include/voice_chat.h":
        # Native storage capacity, not a gameplay/session-count change.
        return replace(text, "VctSession sessions[3];",
                       "VctSession sessions[8];")
    if relative == "src/voice_chat.c":
        for declaration in (
            "extern void MIC_StartAutoSamplingAsync(MICAutoParam *param, void (*callback)(MICResult, void *), void *arg);",
            "extern u8 *MIC_GetLastSamplingAddress(void);",
            "extern void MIC_StopAutoSampling(void);",
        ):
            text = drop(text, declaration)
        # C's void* conversion supplies the original byte view, with no change
        # to the offset test or the callback/sampling behavior.
        text = replace(text,
            "    if ((u32)(MIC_GetLastSamplingAddress() - address) < size) {",
            "    u8 *lastSamplingAddress = MIC_GetLastSamplingAddress();\n"
            "    if ((u32)(lastSamplingAddress - address) < size) {")

        # Preserve eight packet slots per participant with native stride.
        if text.count("count * 0x23C0 + 32") != 2:
            raise ValueError("Voice-chat packet capacity source drift")
        text = text.replace(
            "count * 0x23C0 + 32",
            "count * (8 * HG_VCT_NATIVE_SLOT_SIZE) + 32")
        # Native ARM64 storage-width adaptation. Preserve the original
        # allocation algorithm; only remove the DS 32-bit pointer assumptions.
        text = replace(text,
            "    u32 allocation;",
            "    void *allocation;")
        text = replace(text,
            "VoiceChat_AllocAligned((void **)&allocation,",
            "VoiceChat_AllocAligned(&allocation,")
        text = replace(text,
            "    *aligned = (void *)(((u32)*allocation + 0x1F) & ~0x1F);",
            "    *aligned = (void *)(((uintptr_t)*allocation + 0x1F) & ~(uintptr_t)0x1F);")
        return '#include <nitro/spi/ARM9/mic.h>\n#include <stdint.h>\n#include <vct/vct_ssp_internal.h>\n#include <vct/vct_audio_internal.h>\n#define HG_VCT_NATIVE_SLOT_SIZE ((sizeof(AudioPacket) > sizeof(PacketBuffer)) ? sizeof(AudioPacket) : sizeof(PacketBuffer))\n' + text
    if relative in PRINTF_DECLARATIONS:
        if relative in LIBC_DECLARATIONS:
            text = native_libc(relative, text)
        for declaration in PRINTF_DECLARATIONS[relative]:
            text = drop(text, declaration)
        return '#include <nitro/os/common/printf.h>\n' + text
    if relative in QSORT_DECLARATIONS:
        text = replace(text, QSORT_DECLARATIONS[relative], "#include <nitro/math/qsort.h>")
        if relative == "src/application/pokewalker/pokewalker_event_log.c":
            text = replace(text,
                "static int PokewalkerEventLog_CompareEntryTimes(PokewalkerEventLogSlot *a, PokewalkerEventLogSlot *b) {",
                "static int PokewalkerEventLog_CompareEntryTimes(const void *first, const void *second) {\n"
                "    const PokewalkerEventLogSlot *a = first;\n    const PokewalkerEventLogSlot *b = second;")
            text = replace(text, "(int (*)(const void *, const void *, void *))PokewalkerEventLog_CompareEntryTimes", "PokewalkerEventLog_CompareEntryTimes")
        return text
    if relative in LIBC_DECLARATIONS:
        text = native_libc(relative, text)
        if relative in (
            'lib/NitroDWC/src/match_browse.c',
            'lib/NitroDWC/src/gp_buffer.c',
        ):
            return adapt_original(relative, text, root)
        return text
    return adapt_original(relative, text, root)



def apply_pristine_compat(relative, text):
    """Apply verified native transformations to pristine upstream input."""
    import hashlib
    import json
    from pathlib import Path

    record = PRISTINE_COMPAT.get(relative)

    if record is None:
        return text

    if hashlib.sha256(text.encode()).hexdigest() != record["pristine_sha256"]:
        raise ValueError("Pristine source drift: " + relative)

    for edit in record["edits"]:
        old = edit["old"]
        if text.count(old) != 1:
            raise ValueError("Native edit context drift: " + relative)
        text = text.replace(old, edit["new"], 1)

    if hashlib.sha256(text.encode()).hexdigest() != record["adapted_sha256"]:
        raise ValueError("Native adaptation output drift: " + relative)

    return text



def remove_stats_assembly_storage(text):
    for name, expected in (
        ("gStatsUploadServer", 4),
        ("gStatsUpload", 16),
    ):
        pattern = (
            r"(?m)^_?" + name + r":[^\n]*\n"
            r"(?:[ \t]*\.(?:byte|zero|space|long|word)"
            r"[ \t]+[^\n]*\n)+"
        )
        matches = list(re.finditer(pattern, text))
        assert len(matches) == 1, (name, matches)
        m = matches[0]
        text = text[:m.start()] + text[m.end():]
        text = re.sub(
            r"(?m)^[ \t]*\.(?:global|globl|private_extern)"
            r"[ \t]+_?" + name + r"[ \t]*\n",
            "",
            text,
        )
    return text



def plaza_wire_abi(relative, text):

    if relative == "src/lobby/lobby_chat_channel_queries.cpp":
        # HG_NATIVE_FULL_CHANNEL_NAME_ABI
        # Adapt all four original C++ calls to the original C ABI.
        # No channel-name algorithm or object-layout changes.

        pattern = (
            r"\bLobbyChat_GetFullChannelName\s*"
            r"\(\s*GetMgr\s*\(\s*\)\s*,"
        )

        text, count = re.subn(
            pattern,
            "HG_NativeFullChannelName(GetMgr(),",
            text,
        )

        if count != 4:
            raise ValueError(
                f"Expected four channel-name ABI calls; found {count}"
            )

        bridge = """
#include "lobby_chat_manager.h"

extern "C" void HG_FullChannelName_C(
    Str *,
    LobbyChatManager *,
    Str *
) __asm__("_LobbyChat_GetFullChannelName");

static Str HG_NativeFullChannelName(
    LobbyChatManager *manager,
    const Str &name
) {
    Str result;
    HG_FullChannelName_C(
        &result,
        manager,
        const_cast<Str *>(&name)
    );
    return result;
}
"""
        return bridge + text


    if relative.endswith("/chat_handlers.c"):
        # These allocations hold arrays of native pointers.
        text = re.sub(
            r"DWCi_GsMalloc\(\s*count\s*\*\s*4\s*\)",
            "DWCi_GsMalloc(count * sizeof(char *))",
            text
        )
        text = re.sub(
            r"\(count\s*\+\s*1\)\s*\*\s*4",
            "(count + 1) * sizeof(char *)",
            text
        )

    if relative == "src/lobby/ppw_lobby.cpp":
        text = replace(
            text,
            "    W8 b44;",
            "    u32 b44[2];"
        )

        anchor = """struct CheckProfileBody {
    WebRequestHeader header;
    UserProfileRecord profile;
};"""

        text = replace(
            text,
            anchor,
            anchor + """
static_assert(sizeof(WebRequestHeader) == 0x14,
              "Nintendo web header extent");
static_assert(sizeof(UserProfileRecord) == 0x94,
              "Nintendo profile wire extent");
static_assert(offsetof(UserProfileRecord, b44) == 0x44,
              "Nintendo profile wire alignment");
static_assert(offsetof(CheckProfileBody, profile) == 0x14,
              "Nintendo request profile offset");
static_assert(sizeof(CheckProfileBody) == 0xA8,
              "Nintendo profile request extent");
"""
        )

    if relative == "src/stats_upload.c":
        start = text.index(
            "    for (i = 0; i < firstLength; i++)"
        )
        end = text.index(
            "    for (i = 0; i < length; i++)",
            start
        )

        old = text[start:end]
        assert "(u32)first" in old

        text = text[:start] + """
    if (firstLength > 0)
        memcpy(buf + 4, first, firstLength);

    if (secondLength > 0)
        memcpy(buf + 4 + firstLength, second, secondLength);

""" + text[end:]

    if relative == "src/lobby/ppw_lobby_update_my_profile.cpp":
        return r"""
#include <string.h>
#include <nitro/types.h>
#include "ppw_lobby_work.h"
#include "lobby_cpp_types.h"

extern "C" void LobbyCharVector_AssignIterRange(
    LobbyCharVector *, ByteIterator, ByteIterator);

extern "C" enum PPWLobbyResult PPW_LobbyUpdateMyProfile(
    const void *profile, u32 len, int force)
{
    PPWLobbyWork *work = gPPWLobbyWork;

    if (!work)
        return PPW_LOBBY_RESULT_ERROR_STATE;

    if (work->state == PPW_LOBBY_STATE_ERROR)
        return PPW_LOBBY_RESULT_ERROR_CONDITION;

    if (work->state != PPW_LOBBY_STATE_READY)
        return PPW_LOBBY_RESULT_ERROR_STATE;

    if (!profile && len)
        return PPW_LOBBY_RESULT_ERROR_PARAM;

    PPWLobbyPlayer &self = work->players.self;

    const bool changed =
        self.userProfile.size != len ||
        (len && memcmp(self.userProfile.data, profile, len));

    if (force)
        self.userProfileChanged = TRUE;

    if (changed) {
        const u8 *first = static_cast<const u8 *>(profile);
        const u8 *last = len ? first + len : first;

        LobbyCharVector_AssignIterRange(
            &self.userProfile,
            ByteIterator(first),
            ByteIterator(last));

        self.userProfileChanged = TRUE;
    }

    self.userProfileReceived = TRUE;

    return PPW_LOBBY_RESULT_SUCCESS;
}
"""

    return text


def hg_chat_return_abi(relative, text):
    # HG_CHAT_ABI_AFTER_WIRE_V1
    # Adapt C++ value-returning calls to original C output-pointer ABI.
    # Run AFTER plaza_wire_abi, preserving its existing four-call bridge.
    import re as _chat_re

    sites = {
        "src/lobby/lobby_chat_channel_queries.cpp": (0, 1),
        "src/lobby/lobby_chat_enter_channel.cpp": (2, 0),
        "src/lobby/lobby_chat_get_channel_mode_async.cpp": (1, 0),
    }

    if relative not in sites:
        return text

    expected_full, expected_nick = sites[relative]

    edits = (
        ("LobbyChat_GetFullChannelName",
         "HG_ChatFullNameABI", expected_full),
        ("LobbyChat_GetUserNick",
         "HG_ChatUserNickABI", expected_nick),
    )

    for original, replacement, expected in edits:
        pattern = (
            r"\b" + original +
            r"\s*\(\s*GetMgr\s*\(\s*\)\s*,"
        )
        text, count = _chat_re.subn(
            pattern,
            replacement + "(GetMgr(),",
            text,
        )
        if count != expected:
            raise ValueError(
                f"ABI drift: {relative}: {original}: "
                f"expected {expected}, found {count}"
            )

    wrappers = ['#include "lobby_chat_manager.h"']

    if expected_full:
        wrappers.append("""
extern "C" void HG_ChatFullNameC(
    Str *, LobbyChatManager *, Str *
) __asm__("_LobbyChat_GetFullChannelName");

static Str HG_ChatFullNameABI(
    LobbyChatManager *manager, const Str &name
) {
    Str result;
    HG_ChatFullNameC(
        &result, manager, const_cast<Str *>(&name)
    );
    return result;
}
""")

    if expected_nick:
        wrappers.append("""
extern "C" void HG_ChatUserNickC(
    Str *, LobbyChatManager *, int
) __asm__("_LobbyChat_GetUserNick");

static Str HG_ChatUserNickABI(
    LobbyChatManager *manager, int userId
) {
    Str result;
    HG_ChatUserNickC(&result, manager, userId);
    return result;
}
""")

    return "\n".join(wrappers) + "\n" + text



def hg_request_map_find_abi(relative, text):
    # HG_REQUEST_MAP_FIND_ABI_V2
    # C++ returns the iterator by value.
    # Original C writes the iterator through x0.
    # The key argument is a pointer to the key pointer.
    import re as _hg_re

    sites = {
        "src/lobby/lobby_chat_channel_callbacks.cpp",
        "src/lobby/lobby_chat_on_enum_channels.cpp",
        "src/lobby/lobby_chat_on_enum_users.cpp",
    }

    if relative not in sites:
        return text

    pattern = _hg_re.compile(
        r"\breturn\s+LobbyRequestMap_Find\s*\(\s*"
        r"&([A-Za-z_]\w*)->requestMap\s*,\s*"
        r"([A-Za-z_]\w*)\s*\)\s*;"
    )

    def replace_call(match):
        manager, key = match.groups()
        if key != "kp":
            raise ValueError("Unexpected request-map key representation")

        return f"""return [&]() {{
    using HGResult = decltype(
        LobbyRequestMap_Find(&{manager}->requestMap, {key})
    );

    static_assert(
        sizeof(HGResult) == sizeof(void *),
        "Request-map iterator ABI changed"
    );

    HGResult result{{}};

    HG_RequestMap_Find_C(
        &result,
        &{manager}->requestMap,
        &{key}
    );

    return result;
}}();"""

    text, count = pattern.subn(replace_call, text)

    if count != 1:
        raise ValueError(
            f"Request-map ABI call-site drift: {relative}: {count}"
        )

    bridge = """
extern "C" void HG_RequestMap_Find_C(
    void *out,
    void *map,
    const void *key
) __asm__("_LobbyRequestMap_Find");

"""

    return bridge + text




# HG_NATIVE_OVERLAY_LIFECYCLE_V2
def native_overlay_lifecycle(text):
    def inject(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError("Overlay source anchor drift: " + old)
        text = text.replace(old, new, 1)

    anchor = '#include "poke_overlay.h"'
    inject(anchor, anchor + """
#if defined(SDK_PORT)
#include "overlay_native.h"
#include <errno.h>
#include <stdio.h>
#endif
""")

    anchor = "BOOL HandleLoadOverlay(FSOverlayID ovyId, PMOverlayLoadType loadType) {"
    inject(anchor, anchor + """
#if defined(SDK_PORT)
    HG_OverlayImage *image = HG_GetOverlayImage(ovyId);
    if (image) {
        switch (loadType) {
        case OVY_LOAD_NORMAL:
        case OVY_LOAD_NOINIT:
        case OVY_LOAD_ASYNC:
            break;
        default:
            GF_ASSERT(FALSE);
            return FALSE;
        }

        /* All original modes complete loading before starting.
         * Native storage ownership is enforced by the allocator. */
        if (!HG_LoadOverlayImage(image)) {
            fprintf(stderr,
                "HG_OVERLAY_LOAD_FAILED id=%u mode=%d errno=%d\\n",
                (unsigned)ovyId, (int)loadType, errno);
            GF_ASSERT(FALSE);
            return FALSE;
        }

        if (!HG_StartOverlayImage(image)) {
            fprintf(stderr,
                "HG_OVERLAY_START_FAILED id=%u errno=%d\\n",
                (unsigned)ovyId, errno);
            GF_ASSERT(FALSE);
            return FALSE;
        }

        return TRUE;
    }
#endif
""")

    anchor = "void UnloadOverlayByID(FSOverlayID ovyId) {"
    inject(anchor, anchor + """
#if defined(SDK_PORT)
    HG_OverlayImage *image = HG_GetOverlayImage(ovyId);
    if (image) {
        if (!HG_OverlayIsResident(image))
            return;

        /* Preserve the SDK destructor chain and unload checks. */
        if (!FS_UnloadOverlay(MI_PROCESSOR_ARM9, ovyId)) {
            fprintf(stderr,
                "HG_OVERLAY_UNLOAD_FAILED id=%u errno=%d\\n",
                (unsigned)ovyId, errno);
            GF_ASSERT(FALSE);
            return;
        }

        return;
    }
#endif
""")
    return text


def hg_adapt_inner(relative, text, root):

    # HG_CANONICAL_RECRUITMENT_ABI
    if relative == 'src/lobby/ppw_lobby_start_recruit.cpp':
        if hashlib.sha256(text.encode()).hexdigest() != 'fdc51fe97b6f221a80b4c901356e5c809a6bea8de5965f0b0e317156ddb9f110':
            raise ValueError('Recruitment source drift')
        return '\n#include <stdio.h>\n#include <string.h>\n#include <nitro/types.h>\n\nextern "C" {\n#include <nitro/rtc.h>\n}\n\n#include "ppw_lobby_work.h"\n#include "lobby_string.h"\n#include "lobby_timer.h"\n#include <nitro/code32.h>\n\nextern "C" char gLobbyFmt_M_IntUnderscoreUint[];\nextern "C" u32 current_time(void);\nextern "C" void DWC_GetDateTime(RTCDate *, RTCTime *);\n\nnamespace HGRecruitNative {\n\nstruct InsertResult {\n    LobbyTimerMapNode *node;\n    int flag;\n};\n\nstatic_assert(sizeof(PPWLobbyRecruitInfo) == 68,\n              "original recruitment wire layout");\n\nstatic BOOL TimerForward(void *) {\n    return PPWLobby_TimerSendRecruitInfo();\n}\n\n}\n\nextern "C" void LobbyTimerMap_Insert(\n    HGRecruitNative::InsertResult *,\n    LobbyTimerMap *,\n    const LobbyTimerMapEntry *\n);\n\nextern "C" enum PPWLobbyResult\nPPW_LobbyStartRecruit(PPWLobbyRecruitInfo *info) {\n    PPWLobbyWork *work = gPPWLobbyWork;\n\n    if (!work)\n        return PPW_LOBBY_RESULT_ERROR_STATE;\n\n    if (work->state == PPW_LOBBY_STATE_ERROR)\n        return PPW_LOBBY_RESULT_ERROR_CONDITION;\n\n    if (work->state != PPW_LOBBY_STATE_READY)\n        return PPW_LOBBY_RESULT_ERROR_STATE;\n\n    if (work->recruiting)\n        return PPW_LOBBY_RESULT_ERROR_STATE;\n\n    work->recruiting = TRUE;\n    work->recruitInfo = *info;\n\n    char name[20] = {};\n    snprintf(name, sizeof(name),\n             gLobbyFmt_M_IntUnderscoreUint,\n             work->userId, current_time() % 1000);\n\n    strncpy(work->recruitInfo.name.text, name,\n            sizeof(work->recruitInfo.name.text) - 1);\n\n    strncpy(info->name.text, name,\n            sizeof(info->name.text) - 1);\n\n    RTCDate date;\n    RTCTime time;\n    DWC_GetDateTime(&date, &time);\n\n    LobbyTimer timer = {\n        RTC_ConvertDateTimeToSecond(&date, &time) - 21,\n        21,\n        nullptr,\n        HGRecruitNative::TimerForward\n    };\n\n    LobbyTimerMapEntry entry;\n    LobbyTimerMap_MakeEntry(\n        &entry, PPW_LOBBY_TIMER_SEND_RECRUIT_INFO, &timer\n    );\n\n    HGRecruitNative::InsertResult result;\n    LobbyTimerMap_Insert(&result, &work->timers, &entry);\n\n    return PPW_LOBBY_RESULT_SUCCESS;\n}\n'


    if relative == 'src/wifi_plaza/wifi_plaza_room.c':

        if hashlib.sha256(text.encode()).hexdigest() != '19743a043aca35e168ccc70978e24e425fbcbdbc42946eb10a5fcb1749382854':
            raise ValueError("Original Plaza room source drift")
        # HG_PLAZA_RESOURCE_ABI
        for old, new in [('void *buf = GfGfxLoader_LoadFromNarc(narcId, member, TRUE, heapID, TRUE);\n            NNSG2dCharacterData *charData;\n\n            NNS_G2dGetUnpackedCharacterData(buf, &charData);', 'NNSG2dCharacterData *charData = NULL;\n            void *buf = GfGfxLoader_GetCharData(narcId, member, TRUE, &charData, heapID);\n            if (!buf || !charData || charData->szByte < 0x100) {\n                __builtin_trap();\n            }'), ('int special, hasMessage, isOwn, message, token;', 'int special, hasMessage, isOwn, token;\n    u16 *message;'), ('message = (int)WiFiPlazaWork_GetWordSet', 'message = WiFiPlazaWork_GetWordSet'), ('hasMessage, (u16 *)message, TRUE);', 'hasMessage, message, TRUE);')]:
            if text.count(old) != 1:
                raise ValueError('Plaza resource ABI source drift')
            text = text.replace(old, new)
        # HG_PLAZA_POINTER_ARRAY_TRAVERSAL
        for before, after in [('cursor = (u8 *)button;\n    for (; i < 3; i++, cursor += 4) {\n        Heap_Free(((WiFiPlazaPanelButton *)cursor)->screenAllocs[0]);', 'cursor = (u8 *)button;\n    for (; i < 3; i++) {\n        Heap_Free(button->screenAllocs[i]);'), ('static void WiFiPlazaPlayerCard_FreeMons(WiFiPlazaPlayerCard *card, WiFiPlazaRoomGraphics *graphics) {\n    int i = 0;\n    u8 *cursor = (u8 *)card;\n    for (; i < 12; i++, cursor += 4) {\n        WiFiPlazaPlayerCard *slot = (WiFiPlazaPlayerCard *)cursor;\n        if (slot->monChars[0]) {\n            Sprite_Delete(slot->monSprites[0]);\n            slot->monSprites[0] = NULL;\n            SpriteTransfer_DeleteCharTransferTask(slot->monChars[0]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_CHAR], slot->monChars[0]);\n            slot->monChars[0] = NULL;\n        }\n    }\n    cursor = (u8 *)card;\n    for (i = 0; i < 4; i++, cursor += 4) {\n        WiFiPlazaPlayerCard *slot = (WiFiPlazaPlayerCard *)cursor;\n        if (slot->monPltts[0]) {\n            SpriteTransfer_DeletePlttTransferTask(slot->monPltts[0]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_PLTT], slot->monPltts[0]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_CELL], slot->monCells[0]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_ANIM], slot->monAnims[0]);\n            slot->monPltts[0] = NULL;\n        }\n    }\n}', 'static void WiFiPlazaPlayerCard_FreeMons(WiFiPlazaPlayerCard *card, WiFiPlazaRoomGraphics *graphics) {\n    int i = 0;\n    for (; i < 12; i++) {\n        if (card->monChars[i]) {\n            Sprite_Delete(card->monSprites[i]);\n            card->monSprites[i] = NULL;\n            SpriteTransfer_DeleteCharTransferTask(card->monChars[i]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_CHAR], card->monChars[i]);\n            card->monChars[i] = NULL;\n        }\n    }\n    for (i = 0; i < 4; i++) {\n        if (card->monPltts[i]) {\n            SpriteTransfer_DeletePlttTransferTask(card->monPltts[i]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_PLTT], card->monPltts[i]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_CELL], card->monCells[i]);\n            DestroySingle2DGfxResObj(graphics->resManagers[GF_GFX_RES_TYPE_ANIM], card->monAnims[i]);\n            card->monPltts[i] = NULL;\n        }\n    }\n}')]:
            if text.count(before) != 1:
                raise ValueError("Plaza pointer traversal source drift")
            text = text.replace(before, after)
        changes = [('Heap_Create(HEAP_ID_3, HEAP_ID_119, 0x3A000);', 'Heap_Create(HEAP_ID_3, HEAP_ID_119, 0x74000);'), ('Heap_Create(HEAP_ID_3, HEAP_ID_120, 0x3D000);', 'Heap_Create(HEAP_ID_3, HEAP_ID_120, 0x7A000);')]
        for old, new in changes:
            if text.count(old) != 1:
                raise ValueError("Plaza heap capacity source drift")
            text = text.replace(old, new)
        return text

    # HG_PLAZA_MODELS_POINTER_WIDTH
    if relative == 'src/wifi_plaza/wifi_plaza_models.c':
        if hashlib.sha256(text.encode()).hexdigest() != 'fa23ffaebd8648c29e6e069d5d41e305df9639d90142390fc7b61487f3ce541a':
            raise ValueError("Original Plaza models source drift")
        old = '((u32)file + offsetof(WiFiPlazaPropResources, animFiles))'
        new = '(file + offsetof(WiFiPlazaPropResources, animFiles))'
        if text.count(old) != 2:
            raise ValueError("Plaza model pointer-cast drift")
        return text.replace(old, new)

    if relative == 'src/poke_overlay.c':
        if hashlib.sha256(text.encode()).hexdigest() != '04988ea2158957761f0e225e58ef646da5500a2f55f23dcf34bad3d7e68b4742':
            raise ValueError('Original poke_overlay.c source drift')
    text = apply_pristine_compat(relative, text)

    if relative == 'src/poke_overlay.c':
        return native_overlay_lifecycle(text)
    record = coordinated.HEADER_ROUTES.get(relative)
    if record and hashlib.sha256(text.encode()).hexdigest() != record['sha256']:
        raise ValueError('Native header routing source drift: ' + relative)
    bounded = COMPILER_BOUNDED_OPERATIONS.get(relative)
    if bounded and hashlib.sha256(text.encode()).hexdigest() != bounded[0]:
        raise ValueError("Bounded compiler source drift: " + relative)
    arm = ARM_INLINE_OPERATIONS.get(relative)
    if arm and hashlib.sha256(text.encode()).hexdigest() != arm[0]:
        raise ValueError("ARM inline source drift: " + relative)
    operation = COMPILER_OPERATIONS.get(relative)
    if operation and hashlib.sha256(text.encode()).hexdigest() != operation[0]:
        raise ValueError("Compiler arithmetic source drift: " + relative)
    try:
        result = _adapt(relative, text, root)
        result = plaza_wire_abi(relative, result)
        result = hg_chat_return_abi(relative, result)
        result = hg_request_map_find_abi(relative, result)
        if relative == "lib/NitroDWC/asm/dwc_lobby_chat_data.s":
            result = remove_stats_assembly_storage(result)
    except ValueError as error:
        if not (record or relative in PRISTINE_COMPAT or relative in SINIT_CALLBACKS or operation or arm or bounded or relative in DWC_ABI_SOURCES or relative in DWC_ABI_HEADERS or relative == 'include/wifi_setup/wifi_setup_share.h' or relative == 'src/poke_overlay.c') or str(error) != 'No native adaptation is registered for ' + relative:
            raise
        result = text
    if relative == 'lib/NitroDWC/src/dwc_main.c':
        # Nintendo DS pointers occupy u32; preserve native ARM64 GT2
        # address-string pointers across both declarations and caller.
        result = replace(
            result,
            'extern u32 gt2AddressToString(u32 addr, u16 port, int flag);',
            'extern char *gt2AddressToString(u32 addr, u16 port, int flag);',
        )
        result = replace(
            result,
            'extern int gt2CreateSocket(void **socket, u32 addr, u32 sendSize, u32 recvSize, void (*errorCallback)(void *socket));',
            'extern int gt2CreateSocket(void **socket, char *addr, u32 sendSize, u32 recvSize, void (*errorCallback)(void *socket));',
        )
        result = replace(
            result,
            '    u16 port;\n    u32 addr;\n    DwcControl *control;',
            '    u16 port;\n    char *addr;\n    DwcControl *control;',
        )
    if relative == 'lib/NitroDWC/src/match_connect.c':
        # GT2 address strings are native pointers, not DS u32 words.
        result = replace(
            result,
            'extern u32 gt2AddressToString(u32 addr, u16 port, int flag);',
            'extern char *gt2AddressToString(u32 addr, u16 port, int flag);',
        )
        result = replace(
            result,
            'extern int gt2Connect(void *socket, int a, u32 remote, char *message, int size, int timeout, void *callbacks, int blocking);',
            'extern int gt2Connect(void *socket, void **connp, const char *remote, char *message, int size, int timeout, void *callbacks, int blocking);',
        )
    if relative == 'src/pokepic.c':
        result = replace(
            result,
            '#include "palette.h"',
            '#include "palette.h"\n#include "gf_gfx_loader.h"',
        )
        result = replace(
            result,
            'nclrFile = AllocAndReadWholeNarcMemberByIdPair((NarcId)pokepicManager->pics[i].template.narcID, pokepicManager->pics[i].template.palDataID, pokepicManager->heapID);\n            NNS_G2dGetUnpackedPaletteData(nclrFile, &plttData);',
            'nclrFile = GfGfxLoader_GetPlttData((NarcId)pokepicManager->pics[i].template.narcID, pokepicManager->pics[i].template.palDataID, &plttData, pokepicManager->heapID);\n            GF_ASSERT(nclrFile != NULL && plttData != NULL);',
        )
        result = replace(
            result,
            'nclrFile = AllocAndReadWholeNarcMemberByIdPair(NARC_poketool_pokegra_otherpoke, NARC_otherpoke_260_NCLR, pokepicManager->heapID);\n                NNS_G2dGetUnpackedPaletteData(nclrFile, &plttData);',
            'nclrFile = GfGfxLoader_GetPlttData(NARC_poketool_pokegra_otherpoke, NARC_otherpoke_260_NCLR, &plttData, pokepicManager->heapID);\n                GF_ASSERT(nclrFile != NULL && plttData != NULL);',
        )
    if relative == 'src/gf_gfx_loader.c':
        result=replace(result, '#include "gf_gfx_loader.h"',
                       '#include "gf_gfx_loader.h"\n#include "g2d/resource_decode.h"')
        for loader,arg in [('Narc','narcId'),('OpenNarc','narc')]:
            result=replace(result,
                f'data = GfGfxLoader_LoadFrom{loader}({arg}, memberNo, FALSE, heapID, FALSE);\n    return GfGfxLoader_GetPlttDataInternal(data, ppPlttData);',
                f'u32 dataSize = 0;\n    data = GfGfxLoader_LoadFrom{loader}_GetSizeOut({arg}, memberNo, FALSE, heapID, FALSE, &dataSize);\n    return GfGfxLoader_GetPlttDataInternal(data, dataSize, heapID, ppPlttData);')
        result=replace(result,
            'GfGfxLoader_GetPlttDataInternal(void *data, NNSG2dPaletteData **ppPlttData)',
            'GfGfxLoader_GetPlttDataInternal(void *data, u32 dataSize, enum HeapID heapID, NNSG2dPaletteData **ppPlttData)',count=2)
        old='''    if (data != NULL) {
        if (!NNS_G2dGetUnpackedPaletteData(data, ppPlttData)) {
            Heap_Free(data);
            return NULL;
        }
    }
    return data;'''
        new='''    HG_NCLR_View decoded;
    *ppPlttData = NULL;
    if (!hg_nclr_decode(data, dataSize, &decoded)) {
        if (data) Heap_Free(data);
        return NULL;
    }
    const size_t alignment = _Alignof(NNSG2dPaletteData);
    size_t tail = ((size_t)dataSize + alignment - 1) & ~(alignment - 1);
    if (tail > UINT32_MAX - sizeof(NNSG2dPaletteData)) {
        Heap_Free(data);
        return NULL;
    }
    size_t colors = decoded.colors - (const unsigned char *)data;
    unsigned char *owner = Heap_Alloc(heapID, (u32)(tail + sizeof(NNSG2dPaletteData)));
    if (!owner) { Heap_Free(data); return NULL; }
    memcpy(owner, data, dataSize);
    NNSG2dPaletteData *native = (NNSG2dPaletteData *)(owner + tail);
    native->fmt = (GXTexFmt)decoded.format;
    native->bExtendedPlt = (BOOL)decoded.extended;
    native->szByte = decoded.size;
    native->pRawData = owner + colors;
    Heap_Free(data);
    *ppPlttData = native;
    return owner;'''
        result=replace(result,old,new)
        for loader,arg in [('Narc','narcId'),('OpenNarc','narc')]:
            result=replace(result,
                f'data = GfGfxLoader_LoadFrom{loader}({arg}, memberNo, isCompressed, heapID, FALSE);\n    return GfGfxLoader_GetCharDataInternal(data, ppCharData);',
                f'u32 dataSize = 0;\n    data = GfGfxLoader_LoadFrom{loader}_GetSizeOut({arg}, memberNo, isCompressed, heapID, FALSE, &dataSize);\n    return GfGfxLoader_GetCharDataInternal(data, dataSize, heapID, ppCharData);')
        result=replace(result,
            'GfGfxLoader_GetCharDataInternal(void *data, NNSG2dCharacterData **ppCharData)',
            'GfGfxLoader_GetCharDataInternal(void *data, u32 dataSize, enum HeapID heapID, NNSG2dCharacterData **ppCharData)',count=2)
        # Both retained views have the same single-allocation ownership. Only
        # the serialized metadata and native record type differ.
        char_old=old.replace('NNS_G2dGetUnpackedPaletteData', 'NNS_G2dGetUnpackedBGCharacterData').replace('ppPlttData','ppCharData')
        char_new=new.replace('HG_NCLR_View','HG_NCGR_View').replace('hg_nclr_decode','hg_ncgr_decode').replace('ppPlttData','ppCharData').replace('NNSG2dPaletteData','NNSG2dCharacterData').replace('decoded.colors','decoded.pixels')
        char_new=char_new.replace('    native->fmt = (GXTexFmt)decoded.format;\n    native->bExtendedPlt = (BOOL)decoded.extended;',
            '    native->H = decoded.height;\n    native->W = decoded.width;\n    native->pixelFmt = (GXTexFmt)decoded.pixel_format;\n    native->mapingType = (GXOBJVRamModeChar)decoded.mapping;\n    native->characterFmt = decoded.character_format;')
        result=replace(result,char_old,char_new)
        # FontSystem keeps only the returned owner and frees it with Heap_Free.
        # Retain wire OAM bytes plus native bank/cells in that single owner,
        # rather than running the DS in-place pointer unpacker over NCER bytes.
        for loader,arg in [('Narc','narcId'),('OpenNarc','narc')]:
            result=replace(result,
                f'data = GfGfxLoader_LoadFrom{loader}({arg}, memberNo, isCompressed, heapID, FALSE);\n    return GfGfxLoader_GetCellBankInternal(data, ppCellBank);',
                f'u32 dataSize = 0;\n    data = GfGfxLoader_LoadFrom{loader}_GetSizeOut({arg}, memberNo, isCompressed, heapID, FALSE, &dataSize);\n    return GfGfxLoader_GetCellBankInternal(data, dataSize, heapID, ppCellBank);')
        for parameter in ['ppCellbank', 'ppCellBank']:
            result=replace(result,
                f'GfGfxLoader_GetCellBankInternal(void *data, NNSG2dCellDataBank **{parameter})',
                f'GfGfxLoader_GetCellBankInternal(void *data, u32 dataSize, enum HeapID heapID, NNSG2dCellDataBank **{parameter})')
        cell_old=old.replace('NNS_G2dGetUnpackedPaletteData','NNS_G2dGetUnpackedCellBank').replace('ppPlttData','ppCellBank')
        cell_new='''    typedef struct { NNSG2dCellData cell; u8 bounds[8]; } NativeBoundedCell;
    size_t payloadSize;
    const u8 *p = hg_g2d_block(data, dataSize, "RECN", "KBEC", &payloadSize);
    *ppCellBank = NULL;
    if (!p || payloadSize < 24) goto invalid;
    u32 count = hg_nclr_u16(p), attributes = hg_nclr_u16(p + 2);
    size_t cellsOffset = hg_nclr_u32(p + 4);
    size_t wireStride = (attributes & 1) ? 16 : 8;
    size_t nativeStride = (attributes & 1) ? sizeof(NativeBoundedCell) : sizeof(NNSG2dCellData);
    if (!count || (attributes & ~1u) || hg_nclr_u32(p + 12) ||
        hg_nclr_u32(p + 16) || hg_nclr_u32(p + 20) ||
        cellsOffset < 24 || cellsOffset > payloadSize ||
        count > (payloadSize - cellsOffset) / wireStride) goto invalid;
    size_t oamOffset = cellsOffset + count * wireStride;
    for (u32 i = 0; i < count; ++i) {
        const u8 *wire = p + cellsOffset + i * wireStride;
        size_t offset = hg_nclr_u32(wire + 4);
        if ((offset & 1) || offset > payloadSize - oamOffset ||
            hg_nclr_u16(wire) > (payloadSize - oamOffset - offset) / 6) goto invalid;
    }
    const size_t alignment = _Alignof(NNSG2dCellDataBank);
    size_t tail = ((size_t)dataSize + alignment - 1) & ~(alignment - 1);
    size_t nativeSize = sizeof(NNSG2dCellDataBank) + count * nativeStride;
    if (tail > UINT32_MAX - nativeSize) goto invalid;
    u8 *owner = Heap_Alloc(heapID, (u32)(tail + nativeSize));
    if (!owner) goto invalid;
    memcpy(owner, data, dataSize);
    NNSG2dCellDataBank *bank = (NNSG2dCellDataBank *)(owner + tail);
    memset(bank, 0, nativeSize);
    u8 *cells = (u8 *)(bank + 1);
    size_t payloadOffset = p - (const u8 *)data;
    for (u32 i = 0; i < count; ++i) {
        const u8 *wire = p + cellsOffset + i * wireStride;
        NNSG2dCellData *cell = (NNSG2dCellData *)(cells + i * nativeStride);
        cell->numOAMAttrs = hg_nclr_u16(wire);
        cell->cellAttr = hg_nclr_u16(wire + 2);
        cell->pOamAttrArray = (NNSG2dCellOAMAttrData *)(owner + payloadOffset + oamOffset + hg_nclr_u32(wire + 4));
        if (attributes & 1) memcpy(((NativeBoundedCell *)cell)->bounds, wire + 8, 8);
    }
    bank->numCells = (u16)count;
    bank->cellBankAttr = (u16)attributes;
    bank->mappingMode = (NNSG2dCharacterDataMapingType)hg_nclr_u32(p + 8);
    bank->pCellDataArrayHead = (NNSG2dCellData *)cells;
    Heap_Free(data);
    *ppCellBank = bank;
    return owner;
invalid:
    if (data) Heap_Free(data);
    return NULL;'''
        result=replace(result,cell_old,cell_new)
    if relative == 'lib/NitroSystem/src/g2d_animation.c':
        result = replace(result,
            'return ((u32)pAnimCtrl->pCurrent - (u32)pAnimCtrl->pAnimSequence->pAnmFrameArray) >> 3;',
            'return (u16)(pAnimCtrl->pCurrent - pAnimCtrl->pAnimSequence->pAnmFrameArray);')
    if relative == 'src/pokemon_summary.c':
        # Both original 0x4400 requests exceed the NCGR pixel extents
        # (main: 0x2000, sub: 0x4000). Use the bounded decoded extent.
        for layer in ('GF_BG_LYR_MAIN_3', 'GF_BG_LYR_SUB_2'):
            result = replace(result,
                layer + ', 0, 0x4400, FALSE, HEAP_ID_19);',
                layer + ', 0, 0, FALSE, HEAP_ID_19);')
        # HG_NATIVE_SUMMARY_HEAP_CAPACITY
        # Additional capacity for native ARM64 allocations.
        # Preserve original heap identity and parent ownership.
        result = replace(
            result,
            'Heap_Create(HEAP_ID_3, HEAP_ID_19, 0x45000);',
            'Heap_Create(HEAP_ID_3, HEAP_ID_19, 0x55000);')
    if relative == 'src/system.c':
        # HG_NATIVE_PLAZA_HEAP_CAPACITY
        # Native ARM64 capacity; preserve DS hardware address mappings.
        result = replace(result,
            '0x11D000, OS_ARENA_MAIN',
            '0x23A000, OS_ARENA_MAIN')

        for count,occurrences in [('160',1),('32',2),('4',1)]:
            result=replace(result,
                f'SysTaskQueue_GetArenaSize({count}), 4)',
                f'SysTaskQueue_GetArenaSize({count}), _Alignof(SysTaskQueue))',count=occurrences)
    if relative == 'src/field/weather_manager.c':
        result=replace(result,
            'files.paletteFile = NARC_AllocAndReadWholeMember(weatherSystem->narc, weatherSystem->bgGfx[bgGfxId].paletteId, HEAP_ID_FIELD1);\n        NNS_G2dGetUnpackedPaletteData(files.paletteFile, &files.paletteData);',
            'files.paletteFile = GfGfxLoader_GetPlttDataFromOpenNarc(weatherSystem->narc, weatherSystem->bgGfx[bgGfxId].paletteId, &files.paletteData, HEAP_ID_FIELD1);')
        result=replace(result,
            'files.charFile = NARC_AllocAndReadWholeMember(weatherSystem->narc, weatherSystem->bgGfx[bgGfxId].charId, HEAP_ID_FIELD1);\n        NNS_G2dGetUnpackedCharacterData(files.charFile, &files.charData);',
            'files.charFile = GfGfxLoader_GetCharDataFromOpenNarc(weatherSystem->narc, weatherSystem->bgGfx[bgGfxId].charId, FALSE, &files.charData, HEAP_ID_FIELD1);')
    if relative == 'lib/NitroSystem/src/g3d_model.c':
        for old,new in [
            ('*(u16 *)((u32)pDict + ofsEntry)', '*(u16 *)(pDict + ofsEntry)'),
            ('(u8 *)((u32)pDict + ofsEntry + 4)', 'pDict + ofsEntry + 4'),
            ('(u8 *)((u32)pData + sizeUnit * idx)', 'pData + sizeUnit * idx'),
            ('idx = (u32)GetDictData2(idx, pResMat + 4); // the dictionary entry, through idx (needed for the match)\n        if (idx) {\n            return (G3dResMatData *)(pResMat + *(u32 *)idx);',
             'u8 *entry = GetDictData2(idx, pResMat + 4);\n        if (entry) {\n            return (G3dResMatData *)(pResMat + *(u32 *)entry);'),
        ]:
            result=replace(result,old,new)
    if relative == 'include/field/map_object_render_internal.h':
        # Define the original renderer before its recursive includes, so the
        # manager can embed it by value in either header inclusion order.
        layout=span(result, 'struct MapObjectRender {', '\n};')
        native_layout=layout
        for name in ['Billboard', 'BillboardResource', 'GF_3DGfxRawResMan', 'ResourceBank', 'MapObjectManager']:
            native_layout=re.sub(r'(?<!\w)'+name+r' \*', 'struct '+name+' *', native_layout)
        result=replace(result,layout,'')
        result=replace(result,'#include "global.h"', '#include "global.h"\n\n'+native_layout)
    if relative == 'include/map_object.h':
        result=replace(result,'#include "field_types_def.h"',
                       '#include "field_types_def.h"\n#include <field/map_object_render_internal.h>')
        result=replace(result,'    u32 render;\n    u8 unk1C[0x108];',
                       '    struct MapObjectRender render;')
    if relative == 'lib/NitroSystem/src/g2d_load.c':
        result=replace(result,
            '    return (const NNSG2dCellData *)((u8 *)pCellBank->pCellDataArrayHead + idx * 8);',
            '    return &pCellBank->pCellDataArrayHead[idx];')
    if relative == 'src/sprite_resource.c':
        # NCER bit 0 selects the original 8-byte cell or 16-byte bounded
        # cell. Their native strides are respectively 16 and 24 bytes.
        for old,new in [
            ('    HGNativeCellWithBR *cells;', '    u8 *cells;\n    u32 wireStride, nativeStride;'),
            ('        attributes != 1 ||', '        (attributes & ~1u) ||'),
            ('    if (cellsOffset < 24 ||',
             '    wireStride = (attributes & 1) ? 16 : 8;\n    nativeStride = (attributes & 1) ? sizeof(HGNativeCellWithBR) : sizeof(NNSG2dCellData);\n\n    if (cellsOffset < 24 ||'),
            ('count > (size - cellsOffset) / 16', 'count > (size - cellsOffset) / wireStride'),
            ('    recordBytes = count * 16;', '    recordBytes = count * wireStride;'),
            ('sizeof(*bank) + count * sizeof(*cells)', 'sizeof(*bank) + count * nativeStride'),
            ('    cells = (HGNativeCellWithBR *)(bank + 1);', '    cells = (u8 *)(bank + 1);'),
            ('        const u8 *wire = p + cellsOffset + i * 16;',
             '        const u8 *wire = p + cellsOffset + i * wireStride;\n        NNSG2dCellData *cell = (NNSG2dCellData *)(cells + i * nativeStride);'),
            ('cells[i].cell.', 'cell->'),
            ('        memcpy(cells[i].bounds, wire + 8, 8);',
             '        if (attributes & 1)\n            memcpy(((HGNativeCellWithBR *)cell)->bounds, wire + 8, 8);'),
        ]:
            count=result.count(old)
            if not count: raise ValueError('NCER adaptation source drift: ' + old)
            result=replace(result,old,new,count=count)
    if relative == 'src/sprite_resource.c':
        # HG_NATIVE_NCER_VIEW: native 64-bit cell/VRAM/attribute records.
        view = Path(__file__).parent.joinpath("sdk/templates/cell_view.inc")
        verified = view.read_text()
        if hashlib.sha256(verified.encode()).hexdigest() != "8758177945ab0bff18a2407e87dc9da955e27b30d8a5a57088059d41833b57bd":
            raise ValueError("Native NCER decoder source drift")
        begin = result.index(
            "static NNSG2dCellDataBank *HGDecodeCellBank(")
        end = result.index("\n#endif", begin)
        result = result[:begin] + verified.rstrip() + result[end:]
    if relative in SINIT_CALLBACKS:
        callback = SINIT_CALLBACKS[relative]
        original = ('#pragma define_section SINIT ".sinit" abs32 RWX\n'
                    '#pragma section SINIT begin\n'
                    'SDK_FORCE_EXPORT static void (*NitroStaticInit_[])(void) = { ' + callback + ' };\n'
                    '#pragma section SINIT end')
        native = ('SDK_FORCE_EXPORT static void (*NitroStaticInit_[])(void) '
                  '__attribute__((section("__DATA,__ntr_sinit"))) = { ' + callback + ' };')
        result = replace(result, original, native)
    if bounded:
        for old, new, count in bounded[1]:
            result = replace(result, old, new, count=count)
    if arm:
        for old, new in arm[1]:
            result = replace(result, old, new)
    if operation:
        _, declaration, old, new = operation
        result = replace(drop(result, declaration), old, new)
    if record:
        for old, new in coordinated.header_edits(relative, text):
            if old in result:
                result = result.replace(old, new)
            elif new not in result:
                raise ValueError('Native header routing fragment changed: ' + relative + ': ' + old)
    if relative == 'src/application/pokewalker/pokewalker_ir.c':
        result=replace(result,'void *data, u32 address, int size','void *data, uintptr_t address, int size')
        result=replace(result,'(u32)buffer & 3','(uintptr_t)buffer & 3')
        # The final u16 is the original wire address; only the intermediate
        # host pointer conversion changes width.
        result=replace(result,'(u16)(u32)gPokewalkerIrTransfer.data','(u16)(uintptr_t)gPokewalkerIrTransfer.data')
        result,count=re.subn(r'\(u32\)(?=\(?gPokewalkerIrWork\.(?:status|blocks|records|walkerMon)\b)','(uintptr_t)',result)
        if count!=9: raise ValueError('Pokewalker destination casts changed: '+str(count))
        result=replace(result,'&gPokewalkerIrSync','&gPokewalkerIrSync.mutex',count=5)
        result=replace(result,'gPokewalkerIrBuffers, 1','gPokewalkerIrWork.messages, 1')
        result=result.replace('gPokewalkerIrTransfer.', 'gPokewalkerIrSync.')
        result=result.replace('&gPokewalkerIrMessageQueue','&gPokewalkerIrSync.queue')
        result=result.replace('sizes = gPokewalkerIrImageSizes;', 'sizes = &gPokewalkerIrWork.compressedImageSizes;')
        result=result.replace('sizes = gPokewalkerIrStrollSizes;', 'sizes = &gPokewalkerIrWork.compressedStrollSizes;')
        result += '''
_Static_assert(sizeof(PokewalkerIrLink) == 80 && _Alignof(PokewalkerIrLink) == 8, "native link storage");
_Static_assert(sizeof(OSThread) == 424 && _Alignof(OSThread) == 8, "native thread storage");
_Static_assert(sizeof(PokewalkerIrPacket) == 8 && sizeof(PokewalkerIrClock) == 40, "serialized IR packet and clock");
_Static_assert(sizeof(PokewalkerIrIdentity) == 104 && sizeof(PokewalkerMon) == 16, "serialized IR identity and mon");
_Static_assert(sizeof(PokewalkerIrRecord) == 136 && sizeof(PokewalkerIrStatus) == 3404, "serialized IR records");
_Static_assert(sizeof(PokewalkerIrBlocks) == 1736, "serialized IR blocks");
'''
    if relative == 'lib/NitroDWC/src/net_common.c':
        result = adapt_dwc_nas_native_allocation(result)
        # NetStartParams contains two runtime callbacks. Its DS extent is 12;
        # the native extent is 24. Preserve initialization of the whole record.
        result = replace(result, 'MI_CpuFill8(&p, 0, 12);',
                         'MI_CpuFill8(&p, 0, sizeof(p));')
    if relative in DWC_ABI_SOURCES or relative in DWC_ABI_HEADERS:
        result = dwc_native_callback_abi(relative, result)
    result = dwc_native_qr_constructor_abi(relative, result)
    if relative == 'include/wifi_setup/wifi_setup_share.h':
        if hashlib.sha256(text.encode()).hexdigest() != '1d1eb09be0f61b118948ec85b46114c519a203c9703a41addcf386871ec328b6':
            raise ValueError('Original Wi-Fi session header changed')
        result = replace(result, '    int iconCharPath;\n    int iconPalettePath;', '    const char *iconCharPath;\n    const char *iconPalettePath;')
    if relative in ('lib/NitroDWC/src/gs_platform.c','lib/NitroDWC/src/gp_api.c'):
        original, declaration = native_socket_state(text)
        result = replace(result, original, declaration)
        if relative.endswith('/gs_platform.c'):
            result = replace(result, '(char **)(ov00_0221B1B4 - 8)', 'ov00_0221B1AC.aliases')
            # Export the GameSpy wrapper's last SOC error without exporting
            # its private, pointer-bearing runtime state layout to PeerChat.
            result += '\nint HG_NativeGsiLastError(void) { return ov00_0221B1AC.lastError; }\n'
    if relative == 'lib/NitroDWC/src/persist_data.c':
        result = replace(result, '(int *)(ov00_0221B1D8 + 24)', '&ov00_0221B1F0.intValue')
    result = dwc_native_qr_caller_abi(relative, result)
    if relative == 'lib/NitroDWC/src/available_check_poll.c':
        result = replace(result, 'int ov00_0221B0D0;\nAvailableCheckWork ov00_0221B0D8;\nstatic int sNatSock;', '''
/* The original object partition puts the private socket at state+4. Keep
 * its source aliases in one typed native allocation, independent of compiler
 * global ordering. All packet fields keep their original byte widths. */
typedef struct HG_AvailableCheckState {
    int state;
    int socket;
    AvailableCheckWork work;
} HG_AvailableCheckState;
HG_AvailableCheckState HG_NativeAvailableCheckState;
__attribute__((used)) static void HG_AvailableCheckAliases(void) {
    __asm__ volatile(
        ".globl _ov00_0221B0D0\\n.alt_entry _ov00_0221B0D0\\n.set _ov00_0221B0D0,_HG_NativeAvailableCheckState\\n"
        ".globl _ov00_0221B0D8\\n.alt_entry _ov00_0221B0D8\\n.set _ov00_0221B0D8,_HG_NativeAvailableCheckState+8\\n"
        ".globl _ov00_0221B0DC\\n.alt_entry _ov00_0221B0DC\\n.set _ov00_0221B0DC,_HG_NativeAvailableCheckState+12\\n"
        ".globl _ov00_0221B0E0\\n.alt_entry _ov00_0221B0E0\\n.set _ov00_0221B0E0,_HG_NativeAvailableCheckState+16\\n"
        ".globl _ov00_0221B0E5\\n.alt_entry _ov00_0221B0E5\\n.set _ov00_0221B0E5,_HG_NativeAvailableCheckState+21\\n");
}
_Static_assert(__builtin_offsetof(HG_AvailableCheckState,work)==8, "availability state alias");
_Static_assert(sizeof(HG_AvailableCheckState)==0x5c, "availability packet storage");
#define ov00_0221B0D0 HG_NativeAvailableCheckState.state
#define ov00_0221B0D8 HG_NativeAvailableCheckState.work
#define sNatSock HG_NativeAvailableCheckState.socket
''')
    if relative == 'lib/NitroDWC/src/ap_connect.c':
        result = replace(result, 'addr->addr = **(u32 **)*(void **)((u8 *)he + 0xc);',
                         'addr->addr = HG_NativeSocHostAddress(he);')
        result = '#include "wireless/native_access.h"\n' + result
    if relative == 'lib/NitroDWC/src/auth_request.c':
        result = native_network.auth_fields(result, replace)
    if relative == 'src/wifi_connection.c':
        # These are host allocation addresses, not packet fields or game state.
        for pointer in ('raw', 'sWifiConnection->heapMemory',
                        'sWifiConnection->extraHeapMemory', 'sWifiConnection->recvBuffers[aid]'):
            result = replace(result, f'(((u32){pointer} + 31) & ~31)',
                             f'(((uintptr_t){pointer} + 31) & ~(uintptr_t)31)')
        result = replace(result, 'Heap_Alloc((enum HeapID)heapId, sizeof(WifiConnection));',
                         'Heap_Alloc((enum HeapID)heapId, sizeof(WifiConnection) + 31);')
        result = '#include <stdint.h>\n' + result
    if relative in native_network.ACCESS_PINS:
        result = native_network.access(relative, (root / relative).read_text(), result)
    if relative == native_network.HTTP_SOURCE:
        result = native_network.http((root / relative).read_text(), result)
    # HG_OVY0_NATIVE_SOCKET_TAIL_V2
    if relative == 'lib/NitroDWC/src/ap_connect.c':
        result = replace(
            result,
            'extern u8 DWCi_AC_SocketConfigTemplate[];',
            'extern u8 DWCi_AC_SocketConfigTemplate[];\n'
            'extern char sStr_NINTENDO_DS[];'
        )
        result = replace(
            result,
            '    MI_CpuCopy8(DWCi_AC_SocketConfigTemplate, cfg, 0x58);',
            '''    {
        /*
         * The original 72-byte template is followed by a
         * pointer-bearing record. Preserve its 88-byte native
         * destination, widening only the original pointer.
         */
        struct HGSocketConfigTail {
            const char *name;
            u32 option;
            u32 reserved;
        };
        _Static_assert(sizeof(struct HGSocketConfigTail) == 16,
                       "OVY_0 socket tail ABI");
        const struct HGSocketConfigTail tail = {
            sStr_NINTENDO_DS, 4, 0
        };
        MI_CpuCopy8(DWCi_AC_SocketConfigTemplate, cfg, 72);
        MI_CpuCopy8(&tail, (u8 *)cfg + 72, sizeof(tail));
    }'''
        )
    return result


def native_socket_state(text):
    """The zero word at guest +0 is the null-terminated host alias list.

    No original operation accesses unk0 as an integer. lastError at guest +4
    is a separate scalar and must not become the upper half of that pointer.
    Both original declarations and the measured storage ABI use this view.
    """
    match = re.search(r'typedef struct Ov00SocketState \{.*?\} Ov00SocketState;', text, re.S)
    if not match or 'ov00_0221B1AC.unk0' in text:
        raise ValueError('Original socket-state view changed')
    original = match[0]
    if hashlib.sha256(original.encode()).hexdigest() != '237b7e4969e5759324418b002cfaa6ec782071ff861e60044f3b55bbaaf8f9fa':
        raise ValueError('Original socket-state declaration changed')
    return original, replace(original, '    int unk0;', '    char *aliases[1];')



def hg_native_channel_entry_abi(text):
    # HG_NATIVE_CHANNEL_ENTRY_ABI_V1
    # Preserve original C++ construction, copying, insertion and destruction.
    replacements = (
        (
            '#include <nitro/code32.h>',
            '#include <nitro/code32.h>\n#include <cstddef>\n#include <cstdint>'
        ),
        ('    u32 w[6];', '    uintptr_t w[6];'),
        ('    u32 w[3];', '    u32 w[4];\n    String() = default;'),
        (
            '    NamedEntry(const NamedEntry &s)',
            '    NamedEntry() = default;\n    NamedEntry(const NamedEntry &s)'
        ),
        (
            'extern "C" InsertResult LobbyChannelMap_Insert(TreeHdr *t, NamedEntry *e);',
            'extern "C" void LobbyChannelMap_Insert(InsertResult *out, TreeHdr *t, NamedEntry *e);'
        ),
        (
            'extern "C" NamedEntry LobbyChannelMap_MakeEntry(String *name, Entry *src);',
            'extern "C" void LobbyChannelMap_MakeEntry(NamedEntry *out, String *name, Entry *src);'
        ),
        (
            '    NamedEntry ne = LobbyChannelMap_MakeEntry(&a, &e);',
            '    NamedEntry ne;\n    LobbyChannelMap_MakeEntry(&ne, &a, &e);'
        ),
        (
            '    u8 ins = LobbyChannelMap_Insert(&o->tree, &cp).inserted;',
            '    InsertResult insertion{};\n'
            '    LobbyChannelMap_Insert(&insertion, &o->tree, &cp);\n'
            '    u8 ins = insertion.inserted;'
        ),
    )

    for old, new in replacements:
        if text.count(old) != 1:
            raise ValueError("Channel ABI source drift: " + old)
        text = text.replace(old, new, 1)


    # Native LobbyChatManager::channelMap is at 0xB8.
    # The original guest32 Obj uses the obsolete 0x80 offset.
    if text.count("    u8 pad[0x80];") != 1:
        raise ValueError("Channel-map source layout drift")
    text = text.replace(
        "    u8 pad[0x80];",
        "    u8 pad[0xb8];",
        1
    )

    anchor = 'extern "C" void LobbyChannelMap_Insert(InsertResult *out, TreeHdr *t, NamedEntry *e);'

    checks = """
static_assert(sizeof(String) == 16, "native Str width");
static_assert(sizeof(TreeHdr) == 24, "native user-set header width");
static_assert(sizeof(Entry) == 88, "native channel width");
static_assert(offsetof(Entry, t) == 8, "user-set offset");
static_assert(offsetof(Entry, x10) == 32, "user-limit offset");
static_assert(offsetof(Entry, b) == 40, "callback offset");
static_assert(sizeof(NamedEntry) == 104, "native named-entry width");
static_assert(offsetof(NamedEntry, e) == 16, "channel entry offset");
static_assert(sizeof(InsertResult) == 16, "insertion result width");
static_assert(offsetof(Obj, tree) == 0xb8, "channel map offset");
"""

    return text.replace(anchor, checks + "\n" + anchor, 1)

def hg_native_chat_enum_abi(relative, text):
    # HG_NATIVE_CHAT_ENUM_PTR_V1
    # Preserve the original list traversal and callback semantics.
    callback_type = (
        "typedef void (*HG_NativeUserListCallback)(ChatConnection *, "
        "const char *, int, ChatChannelUser **, int *, void *);\n"
    )

    if relative == "src/chat/chat_main.c":
        declaration = (
            "void chatEnumUsersA(ChatConnection *chat, "
            "const char *channel, ChatEnumUsersFunc callback, "
            "void *param, BOOL blocking) {"
        )
        old_call = (
            "ciChannelListUsers(chat, channel, "
            "(ChatUserListFunc)ciEnumUsersCallback, "
            "(int)&enumUsers);"
        )

        if text.count(declaration) != 1 or text.count(old_call) != 1:
            raise ValueError("Chat main enumeration source drift")

        bridge = callback_type + """
extern void HG_Native_ciChannelListUsers(
    ChatConnection *, const char *,
    HG_NativeUserListCallback, void *);

static void HG_NativeEnumUsersBridge(
    ChatConnection *chat, const char *channel,
    int count, ChatChannelUser **users,
    int *modes, void *context
) {
    ciEnumUsersCallback(
        chat, channel, count, users, modes,
        (ChatEnumUsers *)context
    );
}

"""
        text = text.replace(declaration, bridge + declaration, 1)
        text = text.replace(
            old_call,
            "HG_Native_ciChannelListUsers("
            "chat, channel, HG_NativeEnumUsersBridge, &enumUsers);",
            1,
        )
        return text

    if relative == "src/chat/chat_channel.c":
        definition = (
            "void ciChannelListUsers(ChatConnection *chat, "
            "const char *name, ChatUserListFunc callback, int param) {"
        )
        next_function = (
            "BOOL ciInChannel(ChatConnection *chat, const char *name) {"
        )

        if text.count(definition) != 1 or text.count(next_function) != 1:
            raise ValueError("Chat channel enumeration source drift")

        native_definition = (
            callback_type
            + "void HG_Native_ciChannelListUsers("
            "ChatConnection *chat, const char *name, "
            "HG_NativeUserListCallback callback, void *param) {"
        )
        text = text.replace(definition, native_definition, 1)

        compatibility = """
typedef struct HG_ChatUserListCompat {
    ChatUserListFunc callback;
    int param;
} HG_ChatUserListCompat;

static void HG_ChatUserListCompatBridge(
    ChatConnection *chat, const char *name,
    int count, ChatChannelUser **users,
    int *modes, void *context
) {
    HG_ChatUserListCompat *compat =
        (HG_ChatUserListCompat *)context;

    compat->callback(
        chat, name, count, users, modes, compat->param
    );
}

void ciChannelListUsers(
    ChatConnection *chat, const char *name,
    ChatUserListFunc callback, int param
) {
    HG_ChatUserListCompat compat = {callback, param};

    HG_Native_ciChannelListUsers(
        chat, name,
        callback ? HG_ChatUserListCompatBridge : NULL,
        &compat
    );
}

"""
        return text.replace(
            next_function, compatibility + next_function, 1
        )

    return text


def adapt_original(relative, text, root):
    if relative == "include/mystery_gift.h":
        assertions = """
#include <stddef.h>

#ifdef __cplusplus
#define HG_GIFT_ABI static_assert
#else
#define HG_GIFT_ABI _Static_assert
#endif

HG_GIFT_ABI(sizeof(MysteryGiftPokemonTag) == 252, "Gift Pokemon ABI");
HG_GIFT_ABI(offsetof(MysteryGiftPokemonTag, mon) == 4, "Gift Pokemon offset");
HG_GIFT_ABI(sizeof(MysteryGiftData) == 256, "Gift data ABI");
HG_GIFT_ABI(offsetof(MysteryGift, data) == 4, "Gift data offset");
HG_GIFT_ABI(sizeof(MysteryGift) == 260, "Mystery Gift ABI");
HG_GIFT_ABI(sizeof(WonderCardInfo) == 80, "Wonder Card header ABI");
HG_GIFT_ABI(sizeof(WonderCard) == 856, "Wonder Card ABI");
HG_GIFT_ABI(offsetof(WonderCard, info) == 260, "Wonder Card info offset");
HG_GIFT_ABI(offsetof(WonderCard, data) == 4, "Wonder Card data offset");
HG_GIFT_ABI(sizeof(MysteryGiftSave) == 5760, "Mystery Gift save ABI");

#undef HG_GIFT_ABI
"""
        pos = text.rfind("#endif")
        assert pos >= 0
        return text[:pos] + assertions + "\n" + text[pos:]

    if relative == "include/pokemon_types_def.h":
        text = replace(
            text,
            "    /* 0x18 */ u64 ribbonsDS2;",
            "    /* 0x18 */ HG_PokemonRibbonBits ribbonsDS2;"
        )
        text = replace(
            text,
            '#include "seal_case.h"',
            '#include "seal_case.h"\n'
            'typedef u64 HG_PokemonRibbonBits '
            '__attribute__((aligned(4)));'
        )

        assertions = """
#include <stddef.h>

#ifdef __cplusplus
#define HG_MON_ABI static_assert
#else
#define HG_MON_ABI _Static_assert
#endif

HG_MON_ABI(sizeof(PokemonDataBlockC) == 32, "Ribbon block ABI");
HG_MON_ABI(sizeof(PokemonDataBlock) == 32, "Pokemon block ABI");
HG_MON_ABI(sizeof(BoxPokemon) == 136, "BoxPokemon ABI");
HG_MON_ABI(sizeof(PartyPokemon) == 100, "PartyPokemon ABI");
HG_MON_ABI(sizeof(Pokemon) == 236, "Pokemon ABI");
HG_MON_ABI(offsetof(Pokemon, party) == 136, "Pokemon party offset");
HG_MON_ABI(sizeof(PartyCore) == 1424, "PartyCore ABI");
HG_MON_ABI(offsetof(PartyCore, mons) == 8, "Party array offset");

#undef HG_MON_ABI
"""
        pos = text.rfind("#endif")
        assert pos >= 0
        return text[:pos] + assertions + "\n" + text[pos:]
    if relative in ("src/chat/chat_main.c", "src/chat/chat_channel.c"):
        return hg_native_chat_enum_abi(relative, text)
    if relative == "src/lobby/lobby_chat_add_channel.cpp":
        return hg_native_channel_entry_abi(text)


    if relative == "src/lobby/lobby_event_deque_assign.cpp":
        # The original C++ declaration returns a large iterator by
        # value (ARM64 result pointer in x8). The original C function
        # instead takes an explicit output pointer in x0.
        # Call the C ABI directly, preserving the original algorithm.
        old = "LobbyEventDeque_IteratorAt(deque, 0)"
        new = "HG_LobbyIteratorAtNative(deque, 0)"
        if text.count(old) != 1:
            raise ValueError("Lobby deque ABI call site changed")
        anchor = '#include "lobby_event_deque.h"'
        bridge = """
// ARM64 ABI bridge only; original iterator algorithm is untouched.
extern "C" LobbyEventDequeIterator HG_LobbyIteratorAtNative(
    LobbyEventDeque *deque, u32 index
);

__asm__(
    ".text\\n"
    ".p2align 2\\n"
    ".globl _HG_LobbyIteratorAtNative\\n"
    "_HG_LobbyIteratorAtNative:\\n"
    "mov x2, x1\\n"
    "mov x1, x0\\n"
    "mov x0, x8\\n"
    "b _LobbyEventDeque_IteratorAt\\n"
);
"""
        if text.count(anchor) != 1:
            raise ValueError("Lobby deque header location changed")
        return text.replace(anchor, anchor + "\\n" + bridge, 1).replace(old, new, 1)

    if relative == "lib/NitroDWC/src/http_request.c":
        # Find the first hostname delimiter, not a prefix of
        # delimiter characters. Preserve original URL semantics.
        old = "    n = strspn(p, sStr_ColonSlash);"
        new = "    n = strcspn(p, sStr_ColonSlash);"
        if text.count(old) != 1:
            raise ValueError("GHTTP hostname parser source changed")
        return '#include <string.h>\n' + text.replace(old, new, 1)
    if relative == "src/chat/chat_socket.c":
        # The DS SOCL poll/recv implementation does not expose a transient
        # would-block as a closed PeerChat session. On macOS a nonblocking
        # recv may race a readiness observation and return EAGAIN (-6 in
        # SOC's error vocabulary). Preserve EOF (0) and all fatal errors;
        # do not change the original source or its ciDisconnected transition.
        text = replace(
            text,
            "        received = gsSocketRecv(socket->handle, data + length, 4096, 0);\n"
            "        if (received <= 0) {",
            "        received = gsSocketRecv(socket->handle, data + length, 4096, 0);\n"
            "        if (received == SOCKET_ERROR && HG_NativeGsiLastError() == -6) {\n"
            "            return; /* Native SOCL EWOULDBLOCK: try again next tick. */\n"
            "        }\n"
            "        if (received <= 0) {",
        )
        return "extern int HG_NativeGsiLastError(void);\n" + text
    if relative == "src/lobby/lobby_tree_nodes.c":
        # The original DS callback destructor frees ChatCallback.channel
        # at byte offset 20. Native pointer width moves that field to 40.
        # Use the typed owner rather than a serialized DS field offset.
        old = "DWCi_GsFree(P(p, 20));"
        new = "DWCi_GsFree(((ChatCallback *)p)->channel);"
        if text.count(old) != 1:
            raise ValueError("ChatCallback destructor source drift")
        text = (
            '#include "dwc/chat_internal.h"\n'
            '#include <stddef.h>\n'
            '_Static_assert(offsetof(ChatCallback, channel) == 40, '
            '"native ChatCallback.channel layout");\n'
            + text.replace(old, new, 1)
        )



    if relative == 'src/wifi_plaza/wifi_plaza_apps.c':
        # Allocate and initialize complete native argument records.
        # Original DS sizes assume four-byte pointers.
        layouts = (
            ('PlazaNewsArgs', 'newsArgs', 12),
            ('FootprintStampArgs', 'stampArgs', 8),
            ('WiFiPlazaDisconnectArgs', 'disconnectArgs', 12),
            ('WiFiPlazaDisconnectArgs', 'surveyArgs', 12),
        )
        for typename, var, size in layouts:
            old = (
                f'    {typename} *{var};\n'
                f'    u8 *p = Heap_Alloc(heapID, {size});\n'
                '    *out = p;\n'
                + ''.join(f'    p[{i}] = 0;\n' for i in range(size))
                + f'    {var} = *out;'
            )
            new = (
                f'    {typename} *{var} = Heap_Alloc(heapID, sizeof({typename}));\n'
                f'    memset({var}, 0, sizeof({typename}));\n'
                f'    *out = {var};'
            )
            expected = 2 if var == 'surveyArgs' else 1
            if text.count(old) != expected:
                raise ValueError(f'Plaza allocation contract changed: {var}')
            text = text.replace(old, new)

        # Own complete native game argument structures, including
        # the optional voice-chat member. Preserve all original
        # initialization, ownership and destruction operations.
        old = 'sizeof(PlazaGameArgs) - 4'
        if text.count(old) != 4:
            raise ValueError('Plaza game allocation contract changed')
        return text.replace(old, 'sizeof(PlazaGameArgs)')
    if relative == 'lib/NitroDWC/src/gp_buffer.c':
        # Original DS allocation is 24 bytes; native pointer fields
        # expand GpCallbackData to 40 bytes on ARM64.
        old = 'GpCallbackData *data = DWCi_GsMalloc(24);'
        new = 'GpCallbackData *data = DWCi_GsMalloc(sizeof(GpCallbackData));'
        if text.count(old) != 1:
            raise ValueError('GameSpy callback allocation contract changed')
        return text.replace(old, new, 1)
    if relative == 'src/application/bag/bag_app.c':
        # This heap owns native UI, sprite and animation records as well as
        # unchanged cartridge bytes. Reserve native-width headroom locally;
        # the original DS reservation remains the 32-bit case.
        return replace(text, 'Heap_Create(HEAP_ID_3, HEAP_ID_6, 0x42000);',
                       'Heap_Create(HEAP_ID_3, HEAP_ID_6, 0x42000 * (sizeof(void *) / sizeof(u32)));')
    if relative == 'lib/NitroSystem/src/g2d_softsprite.c':
        # The DS geometry ports consume every write. Native register backing
        # alone cannot deliver that stream to the command receiver.
        if hashlib.sha256(text.encode()).hexdigest() != '1f3adbc4bcde2c50a968a29895315c597d9fb1bb76b5b80cd8e44e671b502770':
            raise ValueError('Original software sprite command stream changed')
        first = text.index('    REGType32v *texCoord = &reg_G3_TEXCOORD;')
        last = text.index('\n}', first)
        text = text[:first] + '''    G3_Begin(GX_BEGIN_QUADS);
    G3_Direct1(G3OP_TEXCOORD, s0 | ((u32)t1 << 16));
    G3_Direct2(G3OP_VTX_16, 0x10000000, 0);
    G3_Direct1(G3OP_TEXCOORD, s1 | ((u32)t1 << 16));
    G3_Direct2(G3OP_VTX_16, 0x10001000, 0);
    G3_Direct1(G3OP_TEXCOORD, s1 | ((u32)t0 << 16));
    G3_Direct2(G3OP_VTX_16, 0x1000, 0);
    G3_Direct1(G3OP_TEXCOORD, s0 | ((u32)t0 << 16));
    G3_Direct2(G3OP_VTX_16, 0, 0);
    G3_End();''' + text[last:]
        text = replace(text, '    reg_G3_MTX_STORE = 0;', '    G3_StoreMtx(0);')
        before = '''    reg_G3_MTX_TRANS = px << FX32_SHIFT;
    reg_G3_MTX_TRANS = py << FX32_SHIFT;
    reg_G3_MTX_TRANS = pz << FX32_SHIFT;
    reg_G3_MTX_SCALE = sx << FX32_SHIFT;
    reg_G3_MTX_SCALE = sy << FX32_SHIFT;
    reg_G3_MTX_SCALE = FX32_ONE;'''
        after = '''    G3_Translate((fx32)((u32)px << FX32_SHIFT),
                 (fx32)((u32)py << FX32_SHIFT),
                 (fx32)((u32)pz << FX32_SHIFT));
    G3_Scale((fx32)((u32)sx << FX32_SHIFT),
             (fx32)((u32)sy << FX32_SHIFT), FX32_ONE);'''
        return replace(text, before, after)
    if relative == 'src/sound.c':
        # Attribute getters return addresses of these slots to pointer-typed
        # callers. Each slot must own a complete native handle.
        for name in ('waveOut14Handle', 'waveOut15Handle'):
            text = replace(text, 'u32 ' + name + ';', 'NNSSndWaveOutHandle ' + name + ';')
        text = replace(text, 'u32 cryStopTask;', 'SysTask *cryStopTask;')
        return '#include "sys_task.h"\n' + text
    if relative == 'src/font_sprite.c':
        return replace(text,
            'object->sprites = Heap_Alloc(template->heapID, 12 * count);',
            'object->sprites = Heap_Alloc(template->heapID, sizeof(*object->sprites) * count);')
    if relative == 'src/battle/battle_bag_menu.c':
        return replace(text,
            '#define PAGE_NUMBER_WINDOW(windows) ((Window *)((u32)(windows) + 25 * sizeof(Window)))',
            '#define PAGE_NUMBER_WINDOW(windows) ((windows) + 25)')
    if relative == 'include/battle/battle.h':
        text = replace(text, '    u32 inputTasks[6];', '    SysTaskFunc inputTasks[6];')
        for name in ('drawGraphicsTask', 'criticalHpMusicTask', 'scrollBgTask'):
            text = replace(text, '    u32 ' + name + ';', '    SysTask *' + name + ';')
        return text
    if relative == 'src/battle/battle_main.c':
        for name in ('drawGraphicsTask', 'criticalHpMusicTask', 'scrollBgTask'):
            text = replace(text, 'battleSystem->' + name + ' = (u32)SysTask_',
                           'battleSystem->' + name + ' = SysTask_')
        return text
    if relative in BATTLE_CALLBACK_HEADERS:
        if relative == 'include/battle/battle_022378C0.h':
            text = replace(text, '#include "battle_setup.h"', '#include <battle/battle_setup.h>')
        return replace(text, '#include "battle.h"', '#include <battle/battle.h>')
    if relative == 'src/battle/battle_controller_opponent.c':
        for name in ('selectCommand', 'selectMove', 'selectTarget', 'selectItem',
                     'showMonList', 'drawYesNoBox'):
            text = replace(text, '(u32)(' + name + ')', '(' + name + ')')
        return text
    if relative == 'src/battle/battle_hp_bar.c':
        # OBJ VRAM is a native pointer; keep its upper bits before adding
        # the original DS byte offsets. Adapt only this pinned consumer.
        for name, expected in [('vramAddr', 27), ('vramBaseAddr', 6)]:
            old = '(u32)' + name
            if text.count(old) != expected:
                raise ValueError('Original battle HP bar VRAM casts changed: ' + name)
            text = text.replace(old, '(uintptr_t)' + name)
        return '#include <stdint.h>\n' + text
    if relative == 'src/overlay_94.c':
        # Form-change effects use the same 20-emitter/200-particle SPL pools.
        # Expand both allocation and allocator extent for native structures.
        text = replace(text, '#include "global.h"',
                       '#include "global.h"\n#include "graphics/particle_capacity.h"')
        return replace(text, 'PARTICLE_HEAP_SIZE', 'HG_BATTLE_PARTICLE_WORK_BYTES', count=2)
    if relative == 'src/overlay_06.c':
        # Both the owning allocation and the slot allocator's end pointer must
        # describe the translated native SPL arena. Freeing remains unchanged.
        text = replace(text, '#include "global.h"',
                       '#include "global.h"\n#include "graphics/particle_capacity.h"')
        for old, new in [('0x4800', 'HG_BATTLE_PARTICLE_WORK_BYTES'),
                         ('0x4200', 'HG_BATTLE_PARTICLE_SMALL_WORK_BYTES')]:
            if text.count(old) != 2:
                raise ValueError('Original battle particle workspace changed: ' + old)
            text = text.replace(old, new)
        return text
    if relative == 'src/intro_movie_scene_4.c':
        if hashlib.sha256(text.encode()).hexdigest() != '3b35b82ba7a24d839848f1ff3742a52124fb6a52e8d38cd367a551293e41af3a':
            raise ValueError('Original Scene 4 particle workspace source changed')
        text=replace(text, '#include "global.h"', '#include "global.h"\n#include "graphics/particle_capacity.h"')
        text=replace(text, 'Heap_Alloc(HEAP_ID_INTRO_MOVIE, 0x4800)',
                     'Heap_Alloc(HEAP_ID_INTRO_MOVIE, HG_INTRO_PARTICLE_WORK_BYTES)')
        return replace(text, 'sceneData->particleHeap, 0x4800, TRUE, HEAP_ID_INTRO_MOVIE)',
                       'sceneData->particleHeap, HG_INTRO_PARTICLE_WORK_BYTES, TRUE, HEAP_ID_INTRO_MOVIE)')
    if relative == 'src/system_card.c':
        if hashlib.sha256(text.encode()).hexdigest() != 'cc107d94d9d33f6c55a92492ea971af13d8a0da2d4cef65deac7f2b7b2e4c3d7':
            raise ValueError('Original system-card source changed')
        # Recover the Scene 3 checkpoint's address lowering through the existing
        # libntr RAM owners. No allocation, copied SDK state or guest imports.
        text=replace(text,'#include <nitro/hw/ARM9/mmap.h>','#include <nitro/memorymap.h>')
        text=replace(text,'((void *)0x027FF000)','((void *)(HW_MAIN_MEM + 0x007FF000))')
        text=replace(text,'((void *)0x027FFA80)','((void *)(HW_MAIN_MEM + 0x007FFA80))')
        text=replace(text,'((u32 *)0x027FF00C)','((u32 *)(HW_MAIN_MEM + 0x007FF00C))')
        return replace(text,'*(u32 *)0x027FFC2C','*(u32 *)HW_ROM_BASE_OFFSET_BUF')
    if relative == 'src/application/main_menu/main_menu_shared.c':
        text=replace(text,'u32 gMainMenuUtilWork[13];','extern MainMenuUtilWork gMainMenuUtilWork;')
        text=replace(text,'#define sMainMenuUtilWork ((MainMenuUtilWork *)gMainMenuUtilWork)',
                     '#define sMainMenuUtilWork (&gMainMenuUtilWork)')
        text=replace(text,'gMainMenuUtilVBlankWork[9] = (u32)MainMenuUtil_LoadCardSubScreenPalette;',
                     'sMainMenuUtilWork->vblankCallback = MainMenuUtil_LoadCardSubScreenPalette;')
        text=replace(text,'(MainMenuUtilWork *)(&gMainMenuUtilCryptoHeapId + 1)','&gMainMenuUtilWork',count=2)
        return text+'''
_Static_assert(sizeof(MainMenuUtilWork)==4040 && _Alignof(MainMenuUtilWork)==8,"OVY_74 native work storage");
_Static_assert(__builtin_offsetof(MainMenuUtilWork,sprites)==64,"OVY_74 sprite alias");
_Static_assert(__builtin_offsetof(MainMenuUtilWork,sprites.renderer)==72,"OVY_74 renderer alias");
_Static_assert(__builtin_offsetof(MainMenuUtilWork,giftSprite)==800,"OVY_74 gift pointer");
_Static_assert(__builtin_offsetof(MainMenuUtilWork,vblankCallback)==4032,"OVY_74 callback alias");
'''
    if relative == 'lib/src/nitrocrypto_rc4_fast.c':
        return rc4_guest32(text, native=True)
    if relative == 'src/vs_recorder_menu_app.c':
        # The original interior-label expression addresses root[0].child.
        # Express that same field through its native record, whose stride is 40.
        return replace(text, '*(const VsRecorderMenuEntry **)(sVsRecorderMode6MenuTail + 0x64)',
                       'sVsRecorderRootMenu[0].child')
    # BEGIN NATIVE MATCH KEY ABI
    if relative == 'lib/NitroDWC/src/match_browse.c':
        old_clear = 'MIi_CpuClear32(0, (u32 *)gDwcMatchKeys, 1848);'
        new_clear = 'MIi_CpuClear32(0, (u32 *)gDwcMatchKeys, sizeof(gDwcMatchKeys[0]) * 154);'
        old_callback = '    index *= 12;\n    if (!*((u8 *)gDwcMatchKeys + index)) {\n        return;\n    }\n    if (ov00_0221A949[index]) {\n        qr2_buffer_addA(out, *(void **)((u8 *)ov00_0221A950 + index));\n    } else {\n        qr2_buffer_add_int(out, *(int *)*(void **)((u8 *)ov00_0221A950 + index));\n    }'
        new_callback = '    if (!gDwcMatchKeys[index].id) {\n        return;\n    }\n    if (gDwcMatchKeys[index].isString) {\n        qr2_buffer_addA(out, gDwcMatchKeys[index].value);\n    } else {\n        qr2_buffer_add_int(out, *(int *)gDwcMatchKeys[index].value);\n    }'
        if text.count(old_clear) != 1 or text.count(old_callback) != 1:
            raise ValueError('Match-key native ABI fragment drift')
        return text.replace(old_clear, new_clear).replace(old_callback, new_callback)
    # END NATIVE MATCH KEY ABI
    if relative == "lib/include/nnsys/g2d/g2d_CellTransferManager.h":
        return replace(text, "\nNNS_G2dInitCellTransferStateManager(", "\nint NNS_G2dInitCellTransferStateManager(")
    if relative == "lib/NitroSystem/src/fnd_expheap.c":
        # Host-address adaptation of the unchanged original allocator.
        # Fail if any expected original expression changes.
        changes = [
            ("return (u8 *)(size + (u32)start);",
             "return start + size;"),
            ("region->end = (u8 *)(block->blockSize + (u32)(block + 1));",
             "region->end = (u8 *)(block + 1) + block->blockSize;"),
            ("freeRgnB.start = (u8 *)(size + (u32)address);",
             "freeRgnB.start = address + size;"),
            ("(u8 *)((alignment + (u32)start) & ~alignment)",
             "(u8 *)(((uintptr_t)start + (uintptr_t)alignment) & ~(uintptr_t)alignment)"),
            ("(u8 *)(block->blockSize + (u32)start)",
             "(start + block->blockSize)"),
            ("(u8 *)((u32)(end - size) & ~(alignment - 1))",
             "(u8 *)((uintptr_t)(end - size) & ~(uintptr_t)(alignment - 1))"),
            ("(u32)block < (u32)region->start",
             "(uintptr_t)block < (uintptr_t)region->start"),
            ("(u8 *)(oldSize + ((u32)block + sizeof(ExpHeapBlock)))",
             "((u8 *)(block + 1) + oldSize)"),
            ("(u8 *)(size + (u32)data)",
             "(data + size)"),
            ("(u8 *)(block->blockSize + ((u32)block + sizeof(ExpHeapBlock)))",
             "((u8 *)(block + 1) + block->blockSize)"),
        ]
        for before, after in changes:
            expected = 2 if before == "(u8 *)(size + (u32)data)" else 1
            if text.count(before) != expected:
                raise ValueError("Original ExpHeap expression changed: " + before)
            text = text.replace(before, after, expected)

        # Native metadata contains pointers and requires 8-byte alignment.
        # Preserve requested alignment when it is stricter.
        before_alloc = """    if (size == 0) {
        size = 1;
    }
    size = (size + 3) & ~3;
    if (alignment >= 0) {
        return AllocFromHead__ExpHeap((ExpHeap *)heap, size, alignment);
    }
    return AllocFromTail__ExpHeap((ExpHeap *)heap, size, -alignment);"""
        after_alloc = """    const u32 mask = _Alignof(ExpHeapBlock) - 1;
    if (size == 0) {
        size = 1;
    }
    if (size > UINT32_MAX - mask) {
        return NULL;
    }
    size = (size + mask) & ~mask;
    if (alignment >= 0) {
        if (alignment < (int)_Alignof(ExpHeapBlock)) {
            alignment = _Alignof(ExpHeapBlock);
        }
        return AllocFromHead__ExpHeap((ExpHeap *)heap, size, alignment);
    }
    if (alignment > -(int)_Alignof(ExpHeapBlock)) {
        alignment = -(int)_Alignof(ExpHeapBlock);
    }
    return AllocFromTail__ExpHeap((ExpHeap *)heap, size, -alignment);"""
        if text.count(before_alloc) != 1:
            raise ValueError("Original ExpHeap allocation entry changed")
        text = text.replace(before_alloc, after_alloc, 1)

        before_resize = """    oldSize = block->blockSize;
    size = (size + 3) & ~3;
    if (size == oldSize) {"""
        after_resize = """    oldSize = block->blockSize;
    const u32 mask = _Alignof(ExpHeapBlock) - 1;
    if (size > UINT32_MAX - mask) {
        return 0;
    }
    size = (size + mask) & ~mask;
    if (size == oldSize) {"""
        if text.count(before_resize) != 1:
            raise ValueError("Original ExpHeap resize entry changed")
        text = text.replace(before_resize, after_resize, 1)

        before = """    u8 *end = (u8 *)((size + (u32)startAddress) & ~3);
    startAddress = (void *)(((u32)startAddress + 3) & ~3);
    if ((u32)startAddress > (u32)end || (u32)(end - (u8 *)startAddress) < sizeof(ExpHeap) + sizeof(ExpHeapBlock) + 4) {
        return NULL;
    }
    return (NNSFndHeapHandle)InitExpHeap(startAddress, end, optFlag);"""
        after = """    uintptr_t begin = (uintptr_t)startAddress;
    uintptr_t alignment = _Alignof(ExpHeap);
    if (_Alignof(ExpHeapBlock) > alignment) {
        alignment = _Alignof(ExpHeapBlock);
    }
    uintptr_t mask = alignment - 1;
    if (begin > UINTPTR_MAX - size || begin > UINTPTR_MAX - mask) {
        return NULL;
    }
    uintptr_t end = (begin + size) & ~mask;
    uintptr_t aligned = (begin + mask) & ~mask;
    if (aligned > end ||
        end - aligned < sizeof(ExpHeap) + sizeof(ExpHeapBlock) + 4) {
        return NULL;
    }
    return (NNSFndHeapHandle)InitExpHeap((void *)aligned, (void *)end, optFlag);"""
        if text.count(before) != 1:
            raise ValueError("Original ExpHeap constructor changed")
        text = text.replace(before, after, 1)

        return "#include <stdint.h>\\n" + text
    if relative == "lib/NitroSystem/src/fnd_frameheap.c":
        # Preserve Nintendo's original FrameHeap algorithms.
        # Adapt only host pointer width, bounds and native alignment.

        text = replace(
            text,
            "return ((u32 *)frameHead)[-1];",
            """FrameHeap *heap = (FrameHeap *)(
        (u8 *)frameHead - offsetof(FrameHeap, frame));
    return (u8)heap->head.attribute;""",
        )

        text = replace(
            text,
            """    u32 mask = alignment - 1;
    u8 *next = (u8 *)((mask + (u32)old) & ~mask);
    u8 *end = (u8 *)(size + (u32)next);
    if (end > frameHead->tail) {
        return NULL;
    }
    u32 actual = end - old;""",
            """    if (!alignment || (alignment & (alignment - 1))) {
        return NULL;
    }
    uintptr_t cursor = (uintptr_t)old;
    uintptr_t limit = (uintptr_t)frameHead->tail;
    uintptr_t mask = (uintptr_t)alignment - 1;
    if (cursor > limit || cursor > UINTPTR_MAX - mask) {
        return NULL;
    }
    uintptr_t aligned = (cursor + mask) & ~mask;
    if (aligned > limit || size > limit - aligned ||
        aligned - cursor > UINT32_MAX - size) {
        return NULL;
    }
    u8 *next = (u8 *)aligned;
    u8 *end = (u8 *)(aligned + size);
    u32 actual = (u32)(aligned + size - cursor);""",
        )

        text = replace(
            text,
            """    u32 mask = alignment - 1;
    u8 *next = (u8 *)(((u32)(old - size)) & ~mask);
    if (next < frameHead->head) {
        return NULL;
    }
    u32 actual = old - next;""",
            """    if (!alignment || (alignment & (alignment - 1))) {
        return NULL;
    }
    uintptr_t cursor = (uintptr_t)old;
    uintptr_t floor = (uintptr_t)frameHead->head;
    uintptr_t mask = (uintptr_t)alignment - 1;
    if (cursor < floor || size > cursor - floor) {
        return NULL;
    }
    uintptr_t aligned = (cursor - size) & ~mask;
    if (aligned < floor || cursor - aligned > UINT32_MAX) {
        return NULL;
    }
    u8 *next = (u8 *)aligned;
    u32 actual = (u32)(cursor - aligned);""",
        )

        text = replace(
            text,
            """    u8 *end = (u8 *)((size + (u32)startAddress) & ~3);
    u8 *begin = (u8 *)(((u32)startAddress + 3) & ~3);
    if (begin > end || (u32)(end - begin) < sizeof(FrameHeap)) {
        return NULL;
    }
    return &InitFrameHeap((FrameHeap *)begin, end, optFlag)->head;""",
            """    uintptr_t address = (uintptr_t)startAddress;
    uintptr_t alignment = _Alignof(FrameHeap);
    uintptr_t mask = alignment - 1;
    if (address > UINTPTR_MAX - size ||
        address > UINTPTR_MAX - mask) {
        return NULL;
    }
    uintptr_t end = (address + size) & ~(uintptr_t)3;
    uintptr_t begin = (address + mask) & ~mask;
    if (begin > end || end - begin < sizeof(FrameHeap)) {
        return NULL;
    }
    return &InitFrameHeap((FrameHeap *)begin, (void *)end, optFlag)->head;""",
        )

        text = replace(
            text,
            """    if (size == 0) {
        size = 1;
    }
    size = (size + 3) & ~3;
    if (alignment >= 0) {""",
            """    if (alignment == 0 || alignment == INT_MIN) {
        return NULL;
    }
    if (size == 0) {
        size = 1;
    }
    if (size > UINT32_MAX - 3) {
        return NULL;
    }
    size = (size + 3) & ~3;
    if (alignment >= 0) {""",
        )

        text = replace(
            text,
            """    alignment = abs(alignment);
    p = (void *)(((alignment - 1) + (u32)frameHeap->frame.head) & ~(alignment - 1));
    if ((u32)p > (u32)frameHeap->frame.tail) {
        return 0;
    }
    return (u32)frameHeap->frame.tail - (u32)p;""",
            """    if (alignment == 0 || alignment == INT_MIN) {
        return 0;
    }
    alignment = abs(alignment);
    uintptr_t a = (uintptr_t)alignment;
    if (a & (a - 1)) {
        return 0;
    }
    uintptr_t cursor = (uintptr_t)frameHeap->frame.head;
    uintptr_t limit = (uintptr_t)frameHeap->frame.tail;
    uintptr_t mask = a - 1;
    if (cursor > limit || cursor > UINTPTR_MAX - mask) {
        return 0;
    }
    uintptr_t aligned = (cursor + mask) & ~mask;
    if (aligned > limit) {
        return 0;
    }
    p = (void *)aligned;
    uintptr_t available = limit - (uintptr_t)p;
    return available > UINT32_MAX ? UINT32_MAX : (u32)available;""",
        )

        text = replace(
            text,
            "AllocFromHead__FrameHeap(&frameHeap->frame, sizeof(FrameHeapState), 4)",
            "AllocFromHead__FrameHeap(&frameHeap->frame, sizeof(FrameHeapState), _Alignof(FrameHeapState))",
        )

        return (
            "#include <stdint.h>\n"
            "#include <stddef.h>\n"
            "#include <limits.h>\n"
            + text
        )
    if relative == "lib/NitroSystem/src/fnd_heapcommon.c":
        # Original assembly provides these BSS globals, but its 32-bit
        # storage sizes cannot represent the native pointer-bearing list.
        text = replace(
            text,
            "extern BOOL gFndRootHeapListInitialized;",
            "BOOL gFndRootHeapListInitialized;",
        )
        text = replace(
            text,
            "extern NNSFndList gFndRootHeapList;",
            "NNSFndList gFndRootHeapList;",
        )

        # Preserve the original list algorithm. Only the layout-dependent
        # offset changes: 4 on ARM32, 8 on native ARM64.
        offset = "offsetof(NNSiFndHeapHead, link)"
        text = replace(
            text,
            "NNS_FndInitList(&heap->childList, 4);",
            f"NNS_FndInitList(&heap->childList, {offset});",
        )
        text = replace(
            text,
            "NNS_FndInitList(&gFndRootHeapList, 4);",
            f"NNS_FndInitList(&gFndRootHeapList, {offset});",
        )

        return "#include <stddef.h>\n" + text
    if relative == "include/wifi_setup/wifi_setup_ui.h":
        declaration = span(text, "typedef struct WifiSetupArchiveState {", "} WifiSetupArchiveState;")
        if hashlib.sha256(declaration.encode()).hexdigest() != 'a99d3caacb38b136f9e1c8d51500b6e04fb362c10ee2087335cc0f61e90a1f58':
            raise ValueError("Original Wi-Fi archive layout changed")
        original = "    u8 unk_88[0xE4 - 0x88 - sizeof(FSArchive)];"
        text = replace(text, original, "#ifndef SDK_64BIT\n" + original + "\n#endif")
        checks = ("\n#ifdef SDK_64BIT\n"
            '_Static_assert(_Alignof(WifiSetupArchiveState) >= _Alignof(FSArchive), "Archive state alignment");\n'
            '_Static_assert(offsetof(WifiSetupArchiveState, arc) % _Alignof(FSArchive) == 0, "Embedded archive alignment");\n'
            '_Static_assert(offsetof(WifiSetupArchiveState, lockId) == offsetof(WifiSetupArchiveState, arc) + sizeof(FSArchive), "Native archive has no DS tail padding");\n'
            '_Static_assert(sizeof(WifiSetupArchiveState) <= 0xffffffffu, "Archive allocation size fits u32");\n'
            "#endif\n")
        return replace(text, "} WifiSetupArchiveState;", "} WifiSetupArchiveState;" + checks)
    if relative == "src/wifi_setup/wifi_setup_share.c":
        original = "WifiSetupHeap_AllocZeroed(sizeof(WifiSetupArchiveState), 4)"
        return replace(text, original,
            "WifiSetupHeap_AllocZeroed(sizeof(WifiSetupArchiveState), _Alignof(WifiSetupArchiveState))")
    if relative == "src/party_menu_list_items.c":
        entries, table = party_actions(text)
        original = span(text, "static const u32 _02101CB8[] = {", "\n};")
        text = replace(text, original, table)
        dispatch = "".join(f"        [{name}] = {callback},\n" for name, callback in entries)
        return text + ("\nvoid HG_PartyMenu_InvokeAction(u32 action, PartyMenu *menu, int *state) {\n"
                       "    static const PartyMonContextMenuActionFunc actions[PARTY_MON_CONTEXT_MENU_MAX] = {\n"
                       + dispatch + "    };\n"
                       "    if (action >= PARTY_MON_CONTEXT_MENU_MAX || !actions[action]) __builtin_trap();\n"
                       "    actions[action](menu, state);\n}\n")
    if relative == "src/party_menu.c":
        text = replace(text,
            '    void *nclrFile = NARC_AllocAndReadWholeMember(narc, NARC_plist_gra_plist_gra_00000016_NCLR, HEAP_ID_PARTY_MENU);\n'
            '    NNSG2dPaletteData *plttData;\n'
            '    NNS_G2dGetUnpackedPaletteData(nclrFile, &plttData);',
            '    NNSG2dPaletteData *plttData;\n'
            '    void *nclrFile = GfGfxLoader_GetPlttDataFromOpenNarc(narc, NARC_plist_gra_plist_gra_00000016_NCLR, &plttData, HEAP_ID_PARTY_MENU);')
        for arg in ("&result", "(int *)pState"):
            text = replace(text, f"((PartyMonContextMenuActionFunc)func)(partyMenu, {arg});",
                           f"HG_PartyMenu_InvokeAction(func, partyMenu, {arg});")
        return ("struct PartyMenu;\nextern void HG_PartyMenu_InvokeAction(unsigned int, struct PartyMenu *, int *);\n"
                f'#line 1 {json.dumps(str(root / relative), ensure_ascii=False)}\n' + text)
    if relative == "src/application/main_menu/mystery_gift_beacon.c":
        text = replace(text,
            "((u32)memory + 31) & ~31",
            "((uintptr_t)memory + 31) & ~(uintptr_t)31")
        # ARM32 compiler layout: fixed work is 0x1180, followed by the
        # flexible packet bitmap and up to 31 bytes of alignment padding.
        # Retain the original bitmap capacity when native pointer fields grow.
        text = replace(text, "return 0x16A0;",
                       "return sizeof(MysteryGiftBeaconWork) + (0x16A0 - 0x1180);")
        return '#include <stdint.h>\n' + text
    if relative == "src/application/main_menu/mystery_gift_app.c":
        # Menu tables are the authoritative set of actions. Store small IDs in
        # ListMenu's original u32 field; retain typed, full-width callbacks.
        tables = re.findall(r'static MysteryGiftMenuItem \w+\[\d+\] = \{(.*?)\n\};', text, re.S)
        menu_callbacks = list(dict.fromkeys(callback for table in tables for callback in
            re.findall(r'\{\s*\w+\s*,\s*(MysteryGiftApp_\w+)\s*\}', table)))
        if len(tables) != 7 or len(menu_callbacks) != 16:
            raise ValueError('Review changed Mystery Gift menu actions')
        helper = (
            '/* Native-only ListMenu action IDs; no native pointer enters its u32 field. */\n'
            'static const MysteryGiftMenuFunc HG_MysteryGiftActions[] = {\n'
            '    NULL,\n' + ''.join('    ' + callback + ',\n' for callback in menu_callbacks) + '};\n'
            'static u32 HG_MysteryGiftActionId(MysteryGiftMenuFunc callback) {\n'
            '    for (u32 i = 0; i < sizeof(HG_MysteryGiftActions) / sizeof(HG_MysteryGiftActions[0]); ++i)\n'
            '        if (HG_MysteryGiftActions[i] == callback) return i;\n'
            '    __builtin_trap();\n}\n'
            'static MysteryGiftMenuFunc HG_MysteryGiftAction(u32 id) {\n'
            '    if (id >= sizeof(HG_MysteryGiftActions) / sizeof(HG_MysteryGiftActions[0])) __builtin_trap();\n'
            '    return HG_MysteryGiftActions[id];\n}\n\n')
        signature = 'static void MysteryGiftApp_CreateListMenu(OverlayManager *manager, const MysteryGiftMenuItem *items, int count, Window *window, int msgId) {'
        text = replace(text, signature, helper + signature)
        text = replace(text, '(int)items[i].func', 'HG_MysteryGiftActionId(items[i].func)')
        text = replace(text, '(MysteryGiftMenuFunc)input', 'HG_MysteryGiftAction(input)', 2)
    if relative in ("src/application/main_menu/main_menu.c",
                    "src/application/main_menu/mystery_gift_app.c"):
        name, data_type, inactive = (
            ("MainMenu_UpdateBeaconWatch", "MainMenuAppData", "12")
            if relative.endswith("/main_menu.c") else
            ("MysteryGiftApp_UpdateBeaconWatch", "MysteryGiftAppData", "MYSTERY_GIFT_BEACON_WATCH_OFF"))
        signature = f"static void {name}({data_type} *data) {{"
        text = replace(text, signature, signature + "\n"
            "    if (!HG_NativeWirelessCanScanDSBeacons()) {\n"
            f"        data->beaconWatchState = {inactive};\n"
            "        return;\n    }")
        return '#include "wireless/native_network.h"\n' + text
    if relative == "src/communication_core.c":
        text = replace(text,
            "sCommCore.work = (CommWork *)(32 - ((u32)sCommCore.allocation & 31) + (u32)sCommCore.allocation);",
            "sCommCore.work = (CommWork *)((u8 *)sCommCore.allocation + 32 - ((uintptr_t)sCommCore.allocation & 31));")
        return "#include <stdint.h>\n" + text
    if relative == "src/comm_state.c":
        text = replace(text,
            "    s32 loginState = WifiConnection_UpdateLogin();\n    sCommState->timer--;",
            "    s32 loginState = WifiConnection_UpdateLogin();\n"
            "    if (!HG_LocalPlazaJoinIsPending()) sCommState->timer--;")
        text = '#include "wireless/local_plaza_join.h"\n' + text
        # Upstream moved this SDK duplicate from the former private header.
        text = drop(text, "typedef struct {\n    u64 x;\n    u64 mul;\n    u64 add;\n} MATHRandContext32;")
        text = replace(text, "    void (*const linkedStates[3])(void);\n    ARRAY_ASSIGN(linkedStates, gCommLinkedStates);",
                       "    void (*const *linkedStates)(void) = gCommLinkedStates;")
        text = replace(text, "DWC_Init((void *)(((u32)work + 31) & ~31))",
                       "DWC_Init((void *)(((uintptr_t)work + 31) & ~(uintptr_t)31))")
        return "#include <stdint.h>\n" + text
    if relative == "src/wireless_manager.c":
        checks = span(text, "typedef char WirelessWorkSizeCheck", "typedef char WirelessWorkBeaconCheck[offsetof(WirelessWork, beaconCount) == 0x1345 ? 1 : -1];")
        text = replace(text, checks, "#ifndef SDK_64BIT\n" + checks + "\n#endif")
        old = "    u32 p = (u32)buffer;\n    u32 mod;\n\n    mod = p << 27;\n    mod = mod >> 27;\n    if (mod != 0) {\n        p += 32 - mod;\n    }"
        text = replace(text, old, "    uintptr_t p = ((uintptr_t)buffer + 31) & ~(uintptr_t)31;")
        text = drop(text, "void WVR_TerminateAsync(void (*callback)(void *), void *arg);")
        return "#include <stdint.h>\n" + text
    if relative == "src/comm_wireless.c":
        check = "typedef char CommWirelessWorkSizeCheck[sizeof(CommWirelessWork) == 0xD98 ? 1 : -1];"
        text = replace(text, check, "#ifndef SDK_64BIT\n" + check + "\n#endif")
        text = drop(text, "int WVR_StartUpAsync(int mode, void (*callback)(void *, int), void *arg);\nint WVR_TerminateAsync(void (*callback)(void *), void *arg);")
        wrappers = ("\nstatic void HG_WVR_StartCallback(void *arg, WVRResult result) {\n"
                    "    CommWireless_OnStartedUp(arg, result != WVR_RESULT_SUCCESS);\n}\n"
                    "static void HG_WVR_TerminateCallback(void *arg, WVRResult result) {\n"
                    "    if (result != WVR_RESULT_SUCCESS) { OS_Terminate(); return; }\n"
                    "    CommWireless_OnTerminated(arg);\n}\n")
        text = replace(text, "static void CommWireless_OnTerminated(void *unused);",
                       "static void CommWireless_OnTerminated(void *unused);" + wrappers)
        text = replace(text, "WVR_StartUpAsync(8, CommWireless_OnStartedUp, NULL) != 1",
                       "WVR_StartUpAsync(8, HG_WVR_StartCallback, NULL) != WVR_RESULT_OPERATING")
        text = replace(text, "WVR_TerminateAsync(CommWireless_OnTerminated, NULL)",
                       "WVR_TerminateAsync(HG_WVR_TerminateCallback, NULL)")
        text = replace(text, "misalignment = (u32)buffer & 0x1F;", "misalignment = (u32)((uintptr_t)buffer & 0x1F);")
        text = replace(text, "remainder = (u32)raw & 0x1F;", "remainder = (u32)((uintptr_t)raw & 0x1F);")
        text = replace(text, "work->beacon = (CommBeacon *)(adjustment + (u32)raw);",
                       "work->beacon = (CommBeacon *)(raw + adjustment);")
        return "#include <stdint.h>\n" + text
    if relative == "src/code_entry.c":
        for reg in ("REG_BLDCNT_ADDR", "REG_DB_BLDCNT_ADDR"):
            text = replace(text, f"G2x_SetBlendAlpha_({reg},", f"G2x_SetBlendAlpha_((u64){reg},")
        return text
    if relative == "src/spin_trade_link.c":
        return drop(text, "u32 MATH_CountPopulation(u32 value);")
    if relative in ("include/drawing_session_link_internal.h", "include/record_mixing/record_mixing_link_internal.h", "lib/include/nitro/wm/wm_internal.h", "lib/include/vct/vct_audio_internal.h"):
        declaration = {"include/drawing_session_link_internal.h": "int MATH_CountPopulation(u32);",
                       "include/record_mixing/record_mixing_link_internal.h": "u32 MATH_CountPopulation(u32);",
                       "lib/include/nitro/wm/wm_internal.h": "int MATH_CountPopulation(u32 value);",
                       "lib/include/vct/vct_audio_internal.h": "int MATH_CountPopulation(u32 value);"}[relative]
        return drop(text, declaration)
    if relative == "include/field/field_fog.h":
        return drop(text, "void G3X_SetFogTable(u32 *fogTable);")
    if relative == "lib/include/nnsys/g3d_render_internal.h":
        for name in ("G3X_GetClipMtx", "G3X_GetVectorMtx"):
            text = drop(text, f"u32 {name}(void *dst);")
        return replace(text,
            'void NNSi_G3dFuncSbc_SHP_InternalDefault(G3dRS *pRS, u32 opt, const G3dResShpData *pShpData);',
            'void NNSi_G3dFuncSbc_SHP_InternalDefault(G3dRS *pRS, u32 opt, const G3dResShpData *pShpData, u32 unusedShpID);')
    if relative in ("lib/NitroSystem/src/gfd_vram_transfer_manager.c", "lib/NitroSystem/src/g3d_kernel.c"):
        names = ["GX_LoadTex", "GX_LoadTexPltt"]
        if relative.endswith("gfd_vram_transfer_manager.c"):
            names += ["GX_LoadClearImageColor", "GX_LoadClearImageDepth"]
        for name in names:
            text = replace(text, f"void {name}(void *src,", f"void {name}(const void *src,")
        if relative.endswith('g3d_kernel.c'):
            # Original allocation formula rounds the fixed header plus node/
            # material u16 map entries. Only the native header/align change;
            # serialized resources and the count/dispatch algorithm do not.
            text = '#include <stddef.h>\n' + text
            for count in ('numMat','numNode'):
                text = replace(text, f'(pResMdl->info.{count} * 2 + 0x1C) & ~3',
                    f'(offsetof(NNSG3dAnmObj,mapData) + pResMdl->info.{count} * sizeof(u16) + '
                    '(_Alignof(NNSG3dAnmObj)-1)) & ~(_Alignof(NNSG3dAnmObj)-1)')
        return text
    if relative in ("lib/NitroSystem/src/g2d_char_canvas.c", "lib/NitroSystem/src/g2d_char_canvas_util.c", "lib/NitroSystem/src/g2d_canvas_arrange.c"):
        return replace(text, "asm { clz x, x }", "x = x ? __builtin_clz((unsigned int)x) : 32;")
    if relative == "src/save_fashion.c":
        text = drop(text, "void MATHi_CRC32InitTableRev(u32 *table, u32 polynomial);")
        text = drop(text, "u32 MATH_CalcCRC32(const u32 *table, const void *data, u32 size);")
        text = replace(text, "    u32 table[256];", "    MATHCRC32Table storage;\n    MATHCRC32Table *table = &storage;")
        return text
    if relative == "src/screen_fade_effects.c":
        return drop(text, "static inline int GX_IsHBlank(void) {\n    return reg_GX_DISPSTAT & REG_GX_DISPSTAT_HBLK_MASK;\n}")
    if relative == "lib/include/nitro/os/ownerInfo.h":
        if hashlib.sha256(text.encode()).hexdigest() != "6d2be5a4fc3b525bab2fbccbe9491e64aee4ff4206b479e958b1fac51452e67d":
            raise ValueError("Original owner-info declarations changed")
        return ("#ifndef NITRO_OS_OWNERINFO_H_\n#define NITRO_OS_OWNERINFO_H_\n#include <stddef.h>\n"
                "#include <nitro/os/common/ownerInfo.h>\n"
                '_Static_assert(sizeof(OSBirthday) == 2 && sizeof(OSOwnerInfo) == 84, "DS owner data sizes");\n'
                '_Static_assert(offsetof(OSOwnerInfo, birthday) == 2 && offsetof(OSOwnerInfo, nickName) == 4, "DS owner fields");\n'
                '_Static_assert(offsetof(OSOwnerInfo, nickNameLength) == 26 && offsetof(OSOwnerInfo, comment) == 28 && offsetof(OSOwnerInfo, commentLength) == 82, "DS owner text offsets");\n'
                "#endif\n")
    if relative == "include/orbit_cursor.h":
        checks = span(text, "typedef char AssertTouchSpriteSize", "typedef char AssertTouchTask[(offsetof(OrbitCursor, task) == 0xF4) ? 1 : -1];")
        native = ('_Static_assert(offsetof(OrbitCursor, sprites) % _Alignof(OrbitCursorSprite) == 0, "Native sprite alignment");\n'
                  '_Static_assert(offsetof(OrbitCursor, task) % _Alignof(void *) == 0, "Native task pointer alignment");')
        return replace(text, checks, "#ifndef SDK_64BIT\n" + checks + "\n#else\n" + native + "\n#endif")
    if relative == "lib/NitroDWC/src/tree-iterator4.h":
        expected = "typedef struct Iterator {\n    void *current;\n#ifdef __cplusplus\n    void Advance();\n#endif\n} Iterator;"
        if span(text, "typedef struct Iterator {", "} Iterator;") != expected:
            raise ValueError("Original Iterator layout changed")
        original = "typedef char DwcTreeIteratorSize4[sizeof(Iterator)==4?1:-1];"
        checks = ("#ifndef SDK_64BIT\n" + original + "\n#else\n"
                  "typedef char DwcTreeIteratorNativeSize[sizeof(Iterator)==sizeof(void*)?1:-1];\n"
                  "typedef char DwcTreeIteratorNativeOffset[offsetof(Iterator,current)==0?1:-1];\n"
                  "typedef char DwcTreeIteratorNativeMember[sizeof(((Iterator*)0)->current)==sizeof(void*)?1:-1];\n"
                  "#ifdef __cplusplus\n"
                  "static_assert(alignof(Iterator)==alignof(void*), \"Iterator alignment\");\n"
                  "#else\n"
                  "_Static_assert(_Alignof(Iterator)==_Alignof(void*), \"Iterator alignment\");\n"
                  "#endif\n#endif")
        return '#include <stddef.h>\n' + replace(text, original, checks)
    if relative in SOUND_FILES:
        declarations, pointer_casts = SOUND_FILES[relative]
        text = callbacks(text, declarations)
        if relative.endswith("snd_internal.h"):
            pm = span(text, "typedef struct PmSleepCallback {", "} PmSleepCallback;")
            text = replace(text, pm, "typedef PMSleepCallbackInfo PmSleepCallback;")
            for name in ("PM_PrependPreSleepCallback", "PM_AppendPostSleepCallback", "PM_DeletePreSleepCallback", "PM_DeletePostSleepCallback"):
                text = drop(text, f"void {name}(PmSleepCallback *info);")
            driver = '#define SND_DRIVER_INFO_SIZE 0x11E0\n\ntypedef struct SndDriverInfo {\n    u8 data[SND_DRIVER_INFO_SIZE];\n} SndDriverInfo;'
            text = replace(text, driver, '#define SND_DRIVER_INFO_SIZE sizeof(SNDDriverInfo)\ntypedef SNDDriverInfo SndDriverInfo;')
            for declaration in SOUND_DECLARATIONS:
                text = drop(text, declaration)
            # Teach C's optimizer the same ownership as the exported labels.
            # Otherwise distinct extern objects may be assumed disjoint even
            # though Mach-O resolves their addresses to the same storage.
            text = '#include <stddef.h>\n' + text
            for view in ("U16", "U32", "U8"):
                text = replace(text, f"}} SndPlayerInfo{view}View;",
                               f"}} __attribute__((may_alias)) SndPlayerInfo{view}View;")
            for name, (owner, ctype, member) in STORAGE_ALIASES.items():
                if not owner.startswith('gSnd'): continue
                if owner == "gSndPlayerInfo":
                    view = {"playerList.numObjects": "U16", "volume": "U8"}.get(member, "U32")
                    expression = f"((SndPlayerInfo{view}View *)((unsigned char *){owner} + offsetof({ctype}, {member})))"
                else:
                    expression = f"({owner}.{member})"
                text += f"\n#define {name} {expression}\n"

        elif relative.endswith("snd/sndarc.h"):
            # FAT records are 16 disk bytes. The two initially zero runtime
            # words at +8 hold one native pointer; pointer alignment must not
            # move the FAT's flexible table from its disk offset of 12.
            text = replace(text, "    u32 reserved;\n} NNSSndArcFileInfo;",
                           "} __attribute__((packed, aligned(4))) NNSSndArcFileInfo;")
            text = '#include <stddef.h>\n' + text
            text += ('\n_Static_assert(sizeof(NNSSndArcFileInfo) == 16, "SDAT FAT record stride");\n'
                     '_Static_assert(offsetof(NNSSndArcFileInfo, mem) == 8, "SDAT runtime pointer slot");\n'
                     '_Static_assert(offsetof(NNSSndArcFat, files) == 12, "SDAT FAT table offset");\n')
        elif relative.endswith("snd_arc_internal.h"):
            text = drop(text, "void SND_AssignWaveArc(void *bank, int index, void *waveArc);")
            text = replace(text, "} SndHeapBlock;", "} __attribute__((aligned(32))) SndHeapBlock;")
            text += ('\n_Static_assert(sizeof(SndHeapBlock) % 32 == 0 && _Alignof(SndHeapBlock) == 32, "Sound payload alignment");\n'
                     '_Static_assert(sizeof(((SndHeapBlock *)0)->data1) == sizeof(uintptr_t), "Sound callback pointer width");\n')
        elif relative.endswith("snd_arc_strm_internal.h"):
            for first, last, alias in (("typedef struct SndInstPos {", "} SndInstPos;", "typedef SNDInstPos SndInstPos;"),
                                       ("typedef struct SndInstData {", "} SndInstData;", "typedef SNDInstData SndInstData;")):
                text = replace(text, span(text, first, last), alias)
            for declaration in WAVE_DECLARATIONS:
                text = drop(text, declaration)
            text += ('\n_Static_assert(sizeof(SNDInstPos) == 8 && sizeof(SNDInstData) == 12, "DS instrument data widths");\n'
                     '_Static_assert(__builtin_offsetof(SNDInstData, param.wave[0]) == 2 && __builtin_offsetof(SNDInstData, param.wave[1]) == 4, "DS instrument wave fields");\n')
        elif relative.endswith("snd_arc_loader_wave.c"):
            text = replace(text, "instData.waveNo", "instData.param.wave[0]")
            text = replace(text, "instData.waveArcIdx", "instData.param.wave[1]")
            text = replace(text, "start = (u32)SND_GetWaveDataAddress(table, index);", "start = SND_GetWaveDataAddress(table, index) != NULL;")
        elif relative.endswith("snd_heap.c"):
            text = replace(text, "u32 alignedAddr = (u32)buffer + 3;", "uintptr_t alignedAddr = (uintptr_t)buffer + _Alignof(struct NNSSndHeap) - 1;")
            text = replace(text, "u8 *start = (u8 *)(alignedAddr & ~3);", "u8 *start = (u8 *)(alignedAddr & ~((uintptr_t)_Alignof(struct NNSSndHeap) - 1));")
        text, count = re.subn(r"\(u32\)(arc|table)\b", r"(uintptr_t)\1", text)
        if count != pointer_casts:
            raise ValueError("Sound callback pointer casts changed: " + relative)
        return text
    if relative in ("lib/NitroSystem/src/snd_system.c", "lib/NitroSystem/src/snd_stream.c"):
        text = replace(text, "preSleep.func", "preSleep.callback")
        return replace(text, "postSleep.func", "postSleep.callback")
    # BEGIN PINNED OVY_0 IDENTITY ADAPTATIONS
    # Exact original members compiled in the native-805 inventory.
    # No generic identity fallback: reject source drift.
    identity_pins = {
        'lib/NitroDWC/src/available_check_poll.c': '2f7c00b54a64e3c44d0c85a8bf48e44133b78e7cd1ad19a0acb25f803f584046',
        'lib/NitroDWC/src/friend_callback.c': '44839943777f78cc9054f86ce4a39402060475a060f73fe980d123779e508c09',
        'lib/NitroDWC/src/friend_list.c': '4a2dec1db1e5af677bc401d596ee769ebf4d09e867d3a25cfd4419001a42adb7',
        'lib/NitroDWC/src/gt_buffer.c': '6f984f0c14533714824f9301905adb198ece168267233905bb7adf8fe3f159f3',
        'lib/NitroDWC/src/match_sync.c': 'd099c09d388dc3dda407b58975c646ecdcb09b08859889a45cb0e175efebd06c',
        'lib/NitroDWC/src/sb_query_engine.c': 'e0d4da44f9d5315b6263920c626627e9fe8d627852e2a3593502660e63538510',
        'src/voice_chat_conference.c': '745041c680007c40ded838a5bc900076ac2b41b40d425b39302eeb7bf6b97177',
    }
    if relative in identity_pins:
        if hashlib.sha256(text.encode()).hexdigest() != identity_pins[relative]:
            raise ValueError('Pinned native identity source drift: ' + relative)
        return text
    # END PINNED OVY_0 IDENTITY ADAPTATIONS
    if relative == "include/comm_state_internal.h":
        # Canonical upstream declaration owner; preserve its definitions.
        return text
    raise ValueError("No native adaptation is registered for " + relative)


SOUND_DECLARATIONS = (
    "const void *SND_RecvCommandReply(u32 flags);",
    "void SND_ReadDriverInfo(SndDriverInfo *info);",
    "BOOL SND_ReadChannelInfo(const SndDriverInfo *driverInfo, int chNo, SNDChannelInfo *chInfo);",
    "BOOL SND_ReadTrackInfo(const SndDriverInfo *driverInfo, int playerNo, int trackNo, SNDTrackInfo *trackInfo);",
    "u16 SND_GetChannelStatus(void);", "int SND_GetPlayerLocalVariable(u32 playerNo, int varNo);",
    "void SND_SetOutputSelector(s32 left, s32 right, s32 channel1, s32 channel3);",
    "void SND_SetupChannelPcm(s32 chNo, s32 format, const void *data, s32 loopMode, s32 loopStart, s32 dataLen, s32 volume, s32 shift, s32 timer, s32 pan);",
    "void SND_SetChannelVolume(u32 chBitMask, s32 volume, s32 shift);",
    "void SND_PrepareSeq(s32 playerNo, const void *seqBase, u32 seqOffset, void *bank);",
)
WAVE_DECLARATIONS = (
    "void SND_DestroyBank(void *bank);", "void SND_DestroyWaveArc(void *waveArc);",
    "u32 SND_GetWaveDataCount(const void *waveArc);", "const void *SND_GetWaveDataAddress(const void *waveArc, int index);",
    "void SND_SetWaveDataAddress(void *waveArc, int index, const void *waveData);",
    "SndInstPos SND_GetFirstInstDataPos(const void *bank);",
    "BOOL SND_GetNextInstData(const void *bank, SndInstData *instData, SndInstPos *instPos);",
)
# Exact counts guard the only native callback fields/signatures and pointer casts
# being widened. Serialized offsets and unrelated u32 fields stay untouched.
SOUND_FILES = {
    "lib/include/nnsys/snd_internal.h": (4, 0),
    "lib/include/nnsys/snd/sndarc.h": (0, 0),
    "lib/include/nnsys/snd_arc_internal.h": (18, 0),
    "lib/include/nnsys/snd_arc_strm_internal.h": (2, 0),
    "lib/NitroSystem/src/snd_heap.c": (2, 0),
    "lib/NitroSystem/src/snd_arc.c": (6, 3),
    "lib/NitroSystem/src/snd_arc_loader.c": (2, 2),
    "lib/NitroSystem/src/snd_arc_loader_wave.c": (10, 1),
    "lib/NitroSystem/src/snd_player.c": (4, 0),
}


# Ownership is explicit; declarations and native layout come from original headers.
# This mechanism also supports future typed assembly BSS objects/member labels.
STORAGE = {
    "nnsys_g3d_snd_bss.s": (
        "gCurrentRenderState gGeBufferState gMatAnmResultBuffer gScaleCache gEvpMtxCache "
        "gSndMainState gSndDriverInfo gSndResourceMgr gSndWaveOuts "
        "gSndFreeSeqPlayerList gSndSeqPlayerPrioList gSndSeqPlayers gSndPlayerInfo "
        "gSndStrmListInitialized gSndStrmList gSndStrmCallbackBuffers "
        "gSndStrmChannels gSndCaptureWork gSndCurrentArc"),
    "nnsys_snd_arc_strm_bss.s": (
        "_021E0950 gSndArcStrmFreeCommandList gSndArcStrmMutex "
        "gSndArcStrmCommandList gSndArcStrmPlayers"),
    "nnsys_g2d_bss.s": (
        "gOamManagerNextId gOamBuffers gRendererWork gCellTransferStateManager "
        "gOamSoftEmuState gCurrentRndCore"),
}
STORAGE_ALIASES = {
    "gGeBufferStateIsLocked": ("gGeBufferState", "G3dGeBufferState", "isLocked"),
    "gScaleCacheScaleY": ("gScaleCache", "G3dScaleCacheEntry", "scale.y"),
    "gScaleCacheScaleZ": ("gScaleCache", "G3dScaleCacheEntry", "scale.z"),
    "gScaleCacheInvScale": ("gScaleCache", "G3dScaleCacheEntry", "invScale"),
    "gScaleCacheInvScaleY": ("gScaleCache", "G3dScaleCacheEntry", "invScale.y"),
    "gScaleCacheInvScaleZ": ("gScaleCache", "G3dScaleCacheEntry", "invScale.z"),
    "gEvpMtxCacheFirstDirMtx": ("gEvpMtxCache", "G3dEvpMtxCache", "dirMtx"),
    "gOamBufferMainOam": ("gOamBuffers", "OamManagerBuffer", "oamBuffer"),
    "gOamBufferMainAffineOwners": ("gOamBuffers", "OamManagerBuffer", "affineOwners"),
    "gOamBufferSubOamOwners": ("gOamBuffers", "OamManagerBuffer[3]", "[1].oamOwners"),
    "gOamBufferSubOam": ("gOamBuffers", "OamManagerBuffer[3]", "[1].oamBuffer"),
    "gOamBufferSubAffineOwners": ("gOamBuffers", "OamManagerBuffer[3]", "[1].affineOwners"),
    "gOamBufferSoftOamOwners": ("gOamBuffers", "OamManagerBuffer[3]", "[2].oamOwners"),
    "gOamBufferSoftOam": ("gOamBuffers", "OamManagerBuffer[3]", "[2].oamBuffer"),
    "gOamBufferSoftAffineOwners": ("gOamBuffers", "OamManagerBuffer[3]", "[2].affineOwners"),
    "gRendererZStack": ("gRendererWork", "G2dRendererWork", "zStack"),
    "gRendererMtxCacheRecords": ("gRendererWork", "G2dRendererWork", "mtxCacheRecords"),
    "_021D956C": ("gRendererWork", "G2dRendererWork", "mtxCacheRecords[0].state"),
    "gRendererMtxStack": ("gRendererWork", "G2dRendererWork", "mtxStack"),
    "gRendererMtxStackTransX": ("gRendererWork", "G2dRendererWork", "mtxStack[0]._20"),
    "gRendererMtxStackTransY": ("gRendererWork", "G2dRendererWork", "mtxStack[0]._21"),
    "gRendererAffineMtxStack": ("gRendererWork", "G2dRendererWork", "affineMtxStack"),
    "gRendererMtxCaches": ("gRendererWork", "G2dRendererWork", "mtxCaches"),
    "gRendererWorkB00": ("gRendererWork", "G2dRendererWork", "cellAnimMtxCaches"),
    "gRendererCellAnimMtxCaches": ("gRendererWork", "G2dRendererWork", "cellAnimMtxCaches"),
    "gRendererCellAnimMtxCacheTable": ("gRendererWork", "G2dRendererWork", "cellAnimMtxCaches.pCaches"),
    "gSndMainPreSleepCallback": ("gSndMainState", "SndMainState", "preSleep"),
    "gSndMainPostSleepCallback": ("gSndMainState", "SndMainState", "postSleep"),
    "gSndPlayerInfoNumPlaying": ("gSndPlayerInfo", "SndPlayerInfo", "playerList.numObjects"),
    "gSndPlayerInfoPlayableSeqCount": ("gSndPlayerInfo", "SndPlayerInfo", "playableSeqCount"),
    "gSndPlayerInfoAllocChBitFlag": ("gSndPlayerInfo", "SndPlayerInfo", "allocChBitFlag"),
    "gSndPlayerInfoVolume": ("gSndPlayerInfo", "SndPlayerInfo", "volume"),
    "gSndCaptureMsgQueue": ("gSndCaptureWork", "SndCaptureWork", "msgQueue"),
    "gSndCaptureState": ("gSndCaptureWork", "SndCaptureWork", "state"),
}


def native_storage(text, source):
    expected = {'nnsys_g3d_snd_bss.s': '9bbefd083d3f43888cea3a587035ae172a3244c5d68a9008717760fe4d69d86a', 'nnsys_snd_arc_strm_bss.s': '0dd6ff53f387e0ef77d942879f24ddbcf75e42ac4ad04d5e6bb5b0c809b58539'}
    expected['nnsys_g2d_bss.s'] = 'e7965b6eb25e8b0ac43c0e31a1f5f3b863cbb04a02696ebefc333f5c6c3388be'
    if hashlib.sha256(text.encode()).hexdigest() != expected[source.name]:
        raise ValueError("Original BSS ownership changed: " + source.name)
    manifest = (source.parent.parent.parent / "main.lsf").read_text()
    group = None
    membership = []
    for line in manifest.splitlines():
        match = re.match(r"^(Static|Overlay|Autoload)\s+(\w+)", line)
        if match:
            group = match.groups()
        if re.fullmatch(r"\s*Object lib/asm/" + re.escape(source.stem) + r"\.o\s*", line):
            membership.append(group)
    if membership != [("Static", "main")]:
        raise ValueError("Storage object absent from original static main image")
    owners = STORAGE[source.name].split()
    labels = dict(re.findall(r"^(\w+):\n\s*\.space (0x[0-9A-Fa-f]+)", text, re.M))
    headers = source.parent.parent / "include/nnsys"
    declarations = "\n".join((headers / name).read_text() for name in
        ("snd_internal.h", "snd_arc_internal.h", "snd_arc_strm_internal.h",
         "g2d_internal.h", "g2d_renderer_internal.h", "g3d_render_internal.h", "g3d_util_internal.h",
         "g3d_anm_mat_internal.h"))
    result = ('#include <stddef.h>\n#include <nnsys/snd_arc_strm_internal.h>\n'
              '#include <nnsys/g2d_renderer_internal.h>\n#include <nnsys/g3d_anm_mat_internal.h>\n')
    for name in owners:
        if name not in labels:
            raise ValueError("Missing original storage label: " + name)
        matches = re.findall(r"^extern ([^;\n]*\b" + re.escape(name)
                             + r"(?:\[[^\]]*\])?);", declarations, re.M)
        if name == 'gRendererWork': matches = ['G2dRendererWork gRendererWork']
        if len(matches) != 1:
            raise ValueError("Ambiguous original storage declaration: " + name)
        result += matches[0] + ";\n"
    aliases = [(name, spec) for name, spec in STORAGE_ALIASES.items() if spec[0] in owners]
    # Clang substitutes the compiler's offsetof constant into assembly. No ARM32
    # or hand-maintained numerical offsets enter Mach-O .set expressions.
    result += '__attribute__((used)) static void hg_storage_aliases(void) {\n'
    for name, (owner, ctype, member) in aliases:
        if name not in labels:
            raise ValueError("Missing original member label: " + name)
        offset = (f'offsetof({ctype}, {member})' if not member.startswith('[') else
                  f'(sizeof(OamManagerBuffer) * {member[1]} + offsetof(OamManagerBuffer, {member[4:]}))')
        if name=='gRendererWorkB00': offset += ' - offsetof(G2dRendererWorkB00, cellAnimIndex)'
        result += (f'    __asm__ volatile(".globl _{name}\\n.set _{name}, _{owner} + %c0"'
                   f' : : "i"({offset}));\n')
    result += '}\n'
    for view in ("U16", "U32", "U8"):
        result += (f'_Static_assert(sizeof(SndPlayerInfo{view}View) == sizeof(SndPlayerInfo), '
                   '"Native player alias stride");\n')
    return result


def nnsys_remaining_data(text):
    """Original main-owned scalar bytes and typed native dispatch/state records."""
    if hashlib.sha256(text.encode()).hexdigest() != '3976c18c03c1220c664dfc2a8ee353cbf9966252ef82efe76e9a7cc28c9983f7':
        raise ValueError('Original NitroSystem initializer data changed')
    blocks = {}
    current = None
    for line in text.splitlines():
        label = re.fullmatch(r'(\w+):', line)
        if label:
            current = label[1]; blocks[current] = []
        elif current and re.match(r'\s*\.(byte|word) ', line):
            blocks[current].append(line.strip())
    def words(name):
        return [v.strip() for line in blocks[name] for v in line.removeprefix('.word ').split(',')
                if line.startswith('.word ')]
    result = ('#include <stddef.h>\n#include <nnsys/fnd_internal.h>\n'
              '#include <nnsys/g2d_renderer_internal.h>\n#include <nnsys/g3d_internal.h>\n'
              '#include <nnsys/g3d_anm_internal.h>\n')
    def table(name, declaration, entries=None):
        nonlocal result
        values = words(name) if entries is None else entries
        result += declaration + ' = {' + ','.join('NULL' if v in ('0','0x00000000') else v for v in values) + '};\n'
    # All of these records contain only fixed-width numeric values. Preserve
    # their entire original bytes and member-label adjacency, including unused
    # tails and the billboard command blocks spanning labelled submatrices.
    numeric = '''gLnkTexVramSlotTable gG2dSoftSpriteCameraUp gG2dSoftSpriteCameraTarget
gObjHeights gObjWidths gCellTransferDstTypes gObjColorModeTexFmts gTexSizeInChars
gObjTexSizeS gObjTexSizeT gRndCoreIdentityMtx gCharShiftTable gObjShapeSizeAttrs
gMatColorMasks gPivotMtxIndices gJntAnmPivotMtxIndices gFrmTexVramRegions
gFrmTexVramRegion1 gFrmTexVramRegion2 _02110998 _021109B0
gRendererContext gRendererTranslationMtx gOamSoftEmuAutoZOffsetStep gAnmObjInitFuncCount
gTexGenTexImageCmds gPrjMapTexImageParam gEnvMapTexImageParam gPrjMapTexMtx
gBillboardCmd gBillboardCmdParams gBillboardMtx gBillboardTrans gBillboardScale
gBillboardYCmd gBillboardYCmdParams gBillboardYMtx gBillboardYTrans gBillboardYScale'''.split()
    public = set(re.findall(r'\.public\s+(\w+)', text))
    assembly = ['.section __DATA,__const', '.p2align 2']
    member_labels = set('''gFrmTexVramRegion1 gFrmTexVramRegion2 _02110998 _021109B0
gRendererTranslationMtx gPrjMapTexImageParam gEnvMapTexImageParam
gBillboardCmdParams gBillboardMtx gBillboardTrans gBillboardScale
gBillboardYCmdParams gBillboardYMtx gBillboardYTrans gBillboardYScale'''.split())
    for name in numeric:
        if any(not line.startswith('.byte ') for line in blocks[name]):
            raise ValueError('Numeric record gained a pointer: '+name)
        if name in {'gFrmTexVramRegions','gRendererContext','gTexGenTexImageCmds','gBillboardCmd','gBillboardYCmd'}:
            assembly += ['.section __DATA,__data', '.p2align 2']
        if name in public: assembly.append('.globl _'+name)
        if name in member_labels: assembly.append('.alt_entry _'+name)
        assembly += ['_'+name+':',*blocks[name]]
    import json
    result += '__asm__('+json.dumps('\n'.join(assembly)+'\n')+');\n'
    result += 'u16 gFrmTexVramSlotCount;\nFrmPlttVramManager gFrmPlttVramManager;\n'
    # Original four callbacks are two consecutive allocator records.
    allocators = words('gFndExpHeapAllocatorFunc')
    if len(allocators)!=4: raise ValueError('Allocator records changed')
    result += ('const NNSFndAllocatorFunc gFndExpHeapAllocatorFunc[2] = {{'+
               ','.join(allocators[:2])+'},{'+','.join(allocators[2:])+'}};\n')
    table('gVramTransferFuncTable', 'void (*const gVramTransferFuncTable[NNS_GFD_DST_MAX])(void *,u32,u32)')
    table('gOamLoadFuncs', 'OamLoadFunc gOamLoadFuncs[5]')
    for name,ctype in [('gAnmCalcFuncNsBva','G3dFuncAnmVis'),('gAnmCalcFuncNsBca','G3dFuncAnmJnt'),
                       ('gAnmCalcFuncNsBtp','G3dFuncAnmMat'),('gAnmCalcFuncNsBma','G3dFuncAnmMat'),
                       ('gAnmBlendVisDefault','NNSG3dFuncAnmBlendVis'),
                       ('gAnmBlendJntDefault','NNSG3dFuncAnmBlendJnt'),
                       ('gAnmBlendMatDefault','NNSG3dFuncAnmBlendMat')]:
        result += ctype+' '+name+' = '+words(name)[0]+';\n'
    for name,decl in [('gSendJointSRTFuncs','G3dFuncSendJointSRT gSendJointSRTFuncs[3]'),
                       ('gGetJointScaleFuncs','G3dFuncGetJointScale gGetJointScaleFuncs[3]'),
                       ('gSbcFuncs','void (*gSbcFuncs[32])(G3dRS *,u32)'),
                       ('gSbcMatFuncs','void (*gSbcMatFuncs[4])(G3dRS *,u32,const G3dResMatData *,u32)'),
                       ('gSbcShpFuncs','void (*gSbcShpFuncs[4])(G3dRS *,u32,const G3dResShpData *,u32)')]:
        if name in {'gSbcMatFuncs','gSbcShpFuncs'}:
            if blocks[name][1] != '.byte '+', '.join(['0x00']*12):
                raise ValueError('SBC NULL callbacks changed')
            table(name,decl,words(name)+['0']*3)
        else: table(name,decl)
    entries = []
    # The first category label and first-function label alias one table. Recover
    # all category bytes and authentic callbacks; ten original slots, five used.
    category = blocks['gAnmObjInitFuncs'][0]
    lines = blocks['gAnmObjInitFuncsFirstFunc']
    for i in range(5):
        raw = [int(v.strip(),0) for v in category.removeprefix('.byte ').split(',')]
        target = lines[i*2].removeprefix('.word ')
        entries.append('{%d,%d,%d,%s}' % (raw[0],raw[1],raw[2]|raw[3]<<8,target))
        if i<4: category = lines[i*2+1]
    result += 'G3dAnmObjInitEntry gAnmObjInitFuncs[10] = {'+','.join(entries)+'};\n'
    # SearchNormal aliases the final five elements of one seven-pointer array.
    # The original setter intentionally indexes through Search4x4[2..6].
    result += ('extern FrmTexVramRegion gFrmTexVramRegions[5];\n'
               'extern FrmTexVramRegion gFrmTexVramRegion1,gFrmTexVramRegion2;\n'
               'FrmTexVramRegion *gFrmTexVramSearch4x4[7] = {\n')
    indices = {'gFrmTexVramRegions':0,'gFrmTexVramRegion1':1,'gFrmTexVramRegion2':2,'_02110998':3,'_021109B0':4}
    result += ','.join('&gFrmTexVramRegions[%d]' % indices[n] for n in
                       words('gFrmTexVramSearch4x4')+words('gFrmTexVramSearchNormal'))+'};\n'
    result += '''__attribute__((used)) static void hg_nnsys_data_aliases(void) {
    __asm__ volatile(".globl _gAnmObjInitFuncsFirstFunc\\n.set _gAnmObjInitFuncsFirstFunc,_gAnmObjInitFuncs+%c0" : : "i"(offsetof(G3dAnmObjInitEntry,func)));
    __asm__ volatile(".globl _gFrmTexVramSearchNormal\\n.set _gFrmTexVramSearchNormal,_gFrmTexVramSearch4x4+%c0" : : "i"(2*sizeof(void *)));
}
_Static_assert(sizeof(G3dAnmObjInitEntry)==16,"native animation init stride");
_Static_assert(sizeof(FrmTexVramRegion)==24,"fixed VRAM numeric record");
_Static_assert(sizeof(G2dRendererContext)==32,"numeric renderer context and matrix");
'''
    return result


def asset_types(kind, text, source):
    if kind == 'native-card-spi-storage':
        if hashlib.sha256(text.encode()).hexdigest() != '5677a289072e2d843d96b1707a892efb0b78c0ea079585db9a996fd2193df9c7':
            raise ValueError('Original CARD SPI storage changed')
        return '''#include <nitro.h>
#include <nitro/card/card_spi_wait_internal.h>
CardSpiWait gCardSpiWait;
u8 gCardSpiCommand[0xBC];
u8 gCardSpiWriteCommand[0xC8];
u16 gCardSpiLockId = 0xFFFD;
_Static_assert(__builtin_offsetof(CardSpiWait,transfer.active) == 8, "native transfer alias");
_Static_assert(__builtin_offsetof(CardSpiWait,transfer.input) == 8 + __builtin_offsetof(CardSpiTransfer,input), "shared input");
_Static_assert(__builtin_offsetof(CardSpiWait,transfer.output) == 8 + __builtin_offsetof(CardSpiTransfer,output), "shared output");
_Static_assert(sizeof(CardSpiWait) == 8 + sizeof(CardSpiTransfer), "shared transfer extent");
__attribute__((used)) static void hg_card_spi_transfer_alias(void) {
    __asm__ volatile(".globl _gCardSpiTransfer\\n.set _gCardSpiTransfer,_gCardSpiWait+%c0" : : "i"(__builtin_offsetof(CardSpiWait,transfer.active)));
}
'''

    if kind == "guest-mi-memory":
        spec = importlib.util.spec_from_file_location("native_mi", Path(__file__).with_name("native_mi.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.translate(text, source)
    if kind == "native-mi-clear32":
        if (source.name != "mi_memory.c" or hashlib.sha256(text.encode()).hexdigest()
                != "7bfc34240ca43ec5c45773a7dad14547b0bb38fe7638c055a0f735e0aa0eb592"):
            raise ValueError("Original MI clear algorithm changed")
        # Direct translation of MIi_CpuClear32's ascending full-word stores.
        # This isolated boundary object does not override the SDK archive.
        return '''#include <stdint.h>
void MIi_CpuClear32(uint32_t data, void *destp, uint32_t size) {
    uint32_t *dest = destp;
    for (uint32_t offset = 0; offset < size; offset += 4)
        *dest++ = data;
}
'''
    if kind == "native-mi-clear-fast":
        if (source.name != "mi_memory.c" or hashlib.sha256(text.encode()).hexdigest()
                != "7bfc34240ca43ec5c45773a7dad14547b0bb38fe7638c055a0f735e0aa0eb592"):
            raise ValueError("Original MI clear algorithm changed")
        # MIi_CpuClearFast: eight ascending word stores per 32-byte block,
        # then individual word stores while the cursor is below the end.
        # Valid SDK inputs are word aligned and a multiple of four bytes.
        # Keep the original final full-word write for a partial trailing word.
        return '''#include <stdint.h>
void MIi_CpuClearFast(uint32_t data, void *destp, uint32_t size) {
    uint32_t *dest = destp;
    uint32_t blocks = size >> 5;
    while (blocks--) {
        dest[0] = data; dest[1] = data; dest[2] = data; dest[3] = data;
        dest[4] = data; dest[5] = data; dest[6] = data; dest[7] = data;
        dest += 8;
    }
    for (uint32_t tail = 0; tail < (size & 31); tail += 4)
        *dest++ = data;
}
'''
    if kind == "native-storage":
        return native_storage(text, source)
    if kind == "g3-probe-tables":
        # Native callback storage, not a widening of any serialized DS format.
        if source.name != "nnsys_data.s":
            raise ValueError("Unexpected G3 table source")
        checks = {
            "gSendTexSRTFuncs": "e5cc7f1c10901b32348b14127d509b202d65c7dc799480fa4a8280f86e95c726",
            "gTexMtxCalcFuncsMaya": "2406a076c144afc0a12a542f4f4e616d9f79e41e97903b9ab65a4f63f98188b1",
            "gTexMtxCalcFuncs3dsMax": "99d53c421528208c37ef65047a3e027b089f34d2f186fe256963a731f6da9803",
            "gTexMtxCalcFuncsXsi": "ad2a7a3edc79bed31c808428e684825cc3c83e43b11d01c66b2a49a7893f1ad6",
        }
        result = '#include <nnsys/g3d_anm_mat_internal.h>\n#include <nnsys/gfd_internal.h>\n'
        # Original main-owned runtime callback storage. Preserve Nintendo's
        # initial failure providers until an original VRAM manager installs its
        # own callbacks; these are native pointers, not serialized DS words.
        for name, ctype, provider in (
            ("NNS_GfdDefaultFuncAllocTexVram", "NNSGfdFuncAllocTexVram", "AllocTexVram_"),
            ("NNS_GfdDefaultFuncFreeTexVram", "NNSGfdFuncFreeTexVram", "FreeTexVram_"),
            ("NNS_GfdDefaultFuncAllocPlttVram", "NNSGfdFuncAllocPlttVram", "AllocPlttVram_"),
            ("NNS_GfdDefaultFuncFreePlttVram", "NNSGfdFuncFreePlttVram", "FreePlttVram_"),
        ):
            original = name + ':\n\t.word ' + provider + '\n'
            if text.count(original) != 1:
                raise ValueError("Original GFD callback initializer changed: " + name)
            result += f'{ctype} {name} = {provider};\n'
        # The original table declares const input, but XSI fills unused fields.
        # Its caller supplies mutable stack storage. Keep that behavior through
        # a type-correct native thunk rather than an incompatible indirect call.
        result += ('static void send_xsi(const G3dMatAnmResult *p) {\n'
                   '    NNSi_G3dSendTexSRTXsi((G3dMatAnmResult *)p);\n}\n')
        for name, digest in checks.items():
            matches = re.findall(r"^" + name + r":\n((?:\s*\.word [A-Za-z0-9_]+\n)+)", text, re.M)
            if len(matches) != 1 or hashlib.sha256(matches[0].encode()).hexdigest() != digest:
                raise ValueError("Original G3 dispatch table changed: " + name)
            entries = re.findall(r"\.word (\w+)", matches[0])
            ctype = "G3dFuncSendTexSRT" if name == "gSendTexSRTFuncs" else "G3dFuncTexMtxCalc"
            result += f'{ctype} {name}[{len(entries)}] = {{\n'
            result += ''.join('    ' + ('send_xsi' if e == 'NNSi_G3dSendTexSRTXsi' else e) + ',\n' for e in entries)
            result += '};\n'
        return result + '\n#ifdef HG_NATIVE_NNSYS_DATA\n' + nnsys_remaining_data(text) + '\n#endif\n'
    if kind == "zukan-enc-template":
        if (hashlib.sha256(text.encode()).hexdigest() != 'be5676e32c49f5c6a8a6e0bec069dc27fd0c2bcea00d8841bd69211ce35c139f'
                or hashlib.sha256(source.with_name("zukan_enc.mk").read_bytes()).hexdigest() != '9afc2fbd6ef49abbc21133674cf71a451565c1273bb4f9762e7efd86b5e34988'):
            raise ValueError("Original encounter asset recipe changed")
        return replace(text, ", @object", ", %object", count=3)
    if kind == "zukan-template":
        # In ARM assembler syntax @ begins a comment, so ELF object types use %.
        return replace(text, ", @object", ", %object", count=12)
    if kind == "ppark-types":
        declaration = span(text, "enum PalParkEncounterType {", "#define PPMONDAT_OFFSET_LAND_SECTOR")
        declaration = declaration[:declaration.rindex("#define PPMONDAT_OFFSET_LAND_SECTOR")]
        return ("typedef unsigned char u8;\n" + declaration
                + '_Static_assert(sizeof(struct PalParkMonsData) == 6, "DS Pal Park data");\n')
    if kind == "resdat-types":
        header = (source.parent / "sprite_resource_header.h").read_text()
        declarations = [
            span(text, "typedef enum GF_GraphicsResourceType {", "} GfGfxResType;"),
            span(text, "typedef struct GF_2DGfxResHeaderNarc {", "} GF_2DGfxResHeaderNarc;"),
            span(text, "typedef struct GF_2DGfxResHeaderNarcList {", "} GF_2DGfxResHeaderNarcList;"),
            span(header, "struct ResdatNarcEntry {", "};"),
        ]
        return ("typedef unsigned int u32;\ntypedef int BOOL;\n#define TRUE 1\n#define FALSE 0\n"
                + "\n".join(declarations)
                + '\n_Static_assert(sizeof(GfGfxResType) == 4 && sizeof(GF_2DGfxResHeaderNarc) == 24, "DS resource records");\n'
                + '_Static_assert(__builtin_offsetof(GF_2DGfxResHeaderNarcList, internal) == 4, "DS resource list");\n'
                + '_Static_assert(sizeof(struct ResdatNarcEntry) == 32, "DS resource entry");\n')
    if kind == "o2narc-reader":
        if hashlib.sha256(text.encode()).hexdigest() != "a98edd26a38234f4bf1000756568ebe1e4c0823786cff7b44bf5cbe85f7ba3a8":
            raise ValueError("Original ELF reader changed")
        start = text.index("void Elf::open(")
        end = text.index("Elf::~Elf()", start)
        return "#include <memory>\n#include <cstdint>\n" + text[:start] + ELF_OPEN + "\n" + text[end:]
    raise ValueError("Unknown asset adaptation kind: " + kind)


ELF_OPEN = """void Elf::open(const string &filename, ios::openmode openmode) {
    ELF_ASSERT(!handle.is_open() && strtab == nullptr && shstrtab == nullptr);
    handle.open(filename, openmode);
    ELF_ASSERT(handle.good());
    handle.seekg(0, ios::end);
    const streamoff file_size = handle.tellg();
    ELF_ASSERT(file_size >= static_cast<streamoff>(sizeof(Elf32_Ehdr)));
    handle.seekg(0);
    handle.read(reinterpret_cast<char *>(&ehdr), sizeof(ehdr));
    ELF_ASSERT(handle.good());
    ELF_ASSERT(memcmp(ehdr.e_ident, ELFMAG, SELFMAG) == 0);
    ELF_ASSERT(ehdr.e_ident[EI_CLASS] == ELFCLASS32);
    ELF_ASSERT(ehdr.e_ident[EI_DATA] == ELFDATA2LSB);
    ELF_ASSERT(ehdr.e_ident[EI_VERSION] == EV_CURRENT);
    ELF_ASSERT(ehdr.e_ehsize == sizeof(Elf32_Ehdr));
    ELF_ASSERT(ehdr.e_shentsize == sizeof(Elf32_Shdr));
    ELF_ASSERT(ehdr.e_shnum != 0 && ehdr.e_shstrndx < ehdr.e_shnum);
    ELF_ASSERT(uint64_t(ehdr.e_shoff) + uint64_t(ehdr.e_shnum) * sizeof(Elf32_Shdr) <= uint64_t(file_size));
    shdr.resize(ehdr.e_shnum);
    handle.seekg(ehdr.e_shoff);
    handle.read(reinterpret_cast<char *>(shdr.data()), shdr.size() * sizeof(Elf32_Shdr));
    ELF_ASSERT(handle.good());
    for (const auto &section : shdr) {
        if (section.sh_type != SHT_NOBITS)
            ELF_ASSERT(uint64_t(section.sh_offset) + section.sh_size <= uint64_t(file_size));
    }

    auto strings = [&](const Elf32_Shdr &section) {
        ELF_ASSERT(section.sh_type == SHT_STRTAB && section.sh_size != 0);
        std::unique_ptr<char[]> data(new char[section.sh_size]);
        handle.seekg(section.sh_offset);
        handle.read(data.get(), section.sh_size);
        ELF_ASSERT(handle.good());
        ELF_ASSERT(data[0] == 0 && data[section.sh_size - 1] == 0);
        return data;
    };
    const auto &section_strings = shdr[ehdr.e_shstrndx];
    auto section_names = strings(section_strings);
    const Elf32_Shdr *symbols = nullptr;
    for (const auto &section : shdr) {
        ELF_ASSERT(section.sh_name < section_strings.sh_size);
        ELF_ASSERT(memchr(section_names.get() + section.sh_name, 0, section_strings.sh_size - section.sh_name));
        if (section.sh_type == SHT_SYMTAB) {
            ELF_ASSERT(symbols == nullptr);
            symbols = &section;
        }
    }
    ELF_ASSERT(symbols != nullptr && symbols->sh_link < shdr.size());
    ELF_ASSERT(symbols->sh_entsize == sizeof(Elf32_Sym) && symbols->sh_size % sizeof(Elf32_Sym) == 0);
    const auto &symbol_strings = shdr[symbols->sh_link];
    // Even when both names use one ELF section, own two separate allocations:
    // the original Elf destructor independently deletes strtab and shstrtab.
    auto symbol_names = strings(symbol_strings);
    sym.resize(symbols->sh_size / sizeof(Elf32_Sym));
    handle.seekg(symbols->sh_offset);
    handle.read(reinterpret_cast<char *>(sym.data()), symbols->sh_size);
    ELF_ASSERT(handle.good());
    for (const auto &symbol : sym) {
        ELF_ASSERT(symbol.st_name < symbol_strings.sh_size);
        ELF_ASSERT(memchr(symbol_names.get() + symbol.st_name, 0, symbol_strings.sh_size - symbol.st_name));
        if (ELF32_ST_TYPE(symbol.st_info) == STT_OBJECT)
            ELF_ASSERT(symbol.st_shndx < shdr.size());
    }
    shstrtab = section_names.release();
    strtab = symbol_names.release();
}
"""


def write_if_changed(path, data):
    if path.exists() and path.read_text() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data)


def rc4_guest32(text, native=False):
    """Finite instruction elaboration of the original unrolled RC4 routine.

    Registers, flags, shifted indexing and store/load order stay explicit. This
    is not a replacement RC4 algorithm or a general guest instruction engine.
    """
    if hashlib.sha256(text.encode()).hexdigest()!='21c109973cd24847da150c828b013c28e261bbc9ecf6c8e660c89f35f6a115f2':
        raise ValueError('Original RC4 ARM source changed')
    match=re.search(r'asm void CRYPTO_RC4FastEncrypt\([^\n]*\) \{\n(.*?)\n\}',text,re.S)
    if not match:raise ValueError('Original RC4 function missing')
    registers = ('u8 *r0=context,*r3=out; const u8 *r1=in; u32 r2=length,r4=0,r5=0,r6=0,r7=0,r8=0,r9=0,lr=0;'
                 if native else 'u32 r0=(u32)context,r1=(u32)in,r2=length,r3=(u32)out,r4=0,r5=0,r6=0,r7=0,r8=0,r9=0,lr=0;')
    body=['void CRYPTO_RC4FastEncrypt(void *context,const void *in,u32 length,void *out) {',
          registers,
          'u32 x,y,z; int negative=0,zero=0,overflow=0;']
    def value(v):
        v=v.strip()
        if re.fullmatch(r'r[0-9]|lr',v):return v
        if re.fullmatch(r'#(?:0x[0-9a-f]+|[0-9]+)',v):return v[1:]+'u'
        if re.fullmatch(r'#-\d+',v):return '(-'+v[2:]+'u)'
        raise ValueError('Unsupported RC4 operand: '+v)
    def shifted(parts):
        if len(parts)==1:return value(parts[0])
        if len(parts)!=2:raise ValueError('RC4 shifted operand')
        m=re.fullmatch(r'(lsr|lsl) #(\d+)',parts[1])
        if not m or not 0<int(m[2])<32:raise ValueError('RC4 shift')
        return '('+value(parts[0])+(' >> ' if m[1]=='lsr' else ' << ')+m[2]+')'
    for raw in match[1].splitlines():
        line=raw.strip()
        if line.startswith('@') and line.endswith(':'):body.append(line[1:]);continue
        op,_,args=line.partition(' ')
        if (op,args)==('stmdb','sp!, {r4, r5, r6, r7, r8, r9, lr}'):
            statement='/* Native ABI preserves the original callee-save/return contract. */'
        elif (op,args)==('ldmia','sp!, {r4, r5, r6, r7, r8, r9, pc}'):statement='return;'
        elif op in ('bmi','bpl','ble','bgt'):
            if not re.fullmatch(r'@L[0-9A-F]+',args):raise ValueError('RC4 branch target')
            condition={'bmi':'negative','bpl':'!negative','ble':'zero || (negative!=overflow)','bgt':'!zero && (negative==overflow)'}[op]
            statement='if('+condition+')goto '+args[1:]+';'
        elif op in ('ldr','ldrb','str','strb'):
            m=re.fullmatch(r'(r\d+), \[(r\d+)(?:, (.*?))?\](?:, #(\d+))?',args)
            if not m:raise ValueError('RC4 memory instruction: '+line)
            reg,base,offset,post=m.groups();address=base+('+'+shifted(offset.split(', ')) if offset else '')
            if native and offset and re.fullmatch(r'#-\d+',offset):
                address=base+offset[1:]
            pointer='((u8 *)('+address+'))' if op.endswith('b') else '((u32 *)('+address+'))'
            statement=reg+'=*'+pointer+';' if op.startswith('ldr') else '*'+pointer+'='+reg+';'
            if native and not op.endswith('b'):
                # The native caller declares its stack context as u8[0x408].
                # memcpy preserves word access without a stronger C alignment
                # or effective-type requirement than the original byte storage.
                statement=('memcpy(&'+reg+','+address+',4);' if op=='ldr'
                           else 'memcpy('+address+',&'+reg+',4);')
            if post:statement+=base+'+='+post+'u;'
        else:
            parts=args.split(', ')
            if op=='mov':statement=value(parts[0])+'='+shifted(parts[1:])+';'
            elif op in ('add','adds','sub','subs','eor','and'):
                dest=value(parts[0]);lhs=value(parts[1]);rhs=shifted(parts[2:]);symbol={'add':'+','adds':'+','sub':'-','subs':'-','eor':'^','and':'&'}[op]
                if op.endswith('s'):
                    statement='x='+lhs+';y='+rhs+';z=x'+symbol+'y;'+dest+'=z;zero=(z==0);negative=((int)z<0);'
                    statement+='overflow=((~(x^y)&(x^z))>>31)!=0;' if op=='adds' else 'overflow=(((x^y)&(x^z))>>31)!=0;'
                else:statement=dest+'='+lhs+symbol+rhs+';'
            else:raise ValueError('Unsupported original RC4 instruction: '+line)
        body.append(statement+' /* '+line+' */')
    body.append('}')
    return ('#include <string.h>\n' if native else '')+text[:match.start()]+'\n'.join(body)+text[match.end():]

# These existing pristine corrections repair declarations and object ownership,
# not LP64 layouts. sizeof(LnkVramBlock) remains 16 in the original ARM32 ABI.
GUEST32_PRISTINE_COMPAT = (
    'src/colosseum.c',
    'src/communication_club_link.c',
    'src/union_room.c',
    'lib/NitroSystem/src/gfd_linked_list_tex_vram_man.c',
    'lib/NitroSystem/src/gfd_linked_list_tex_vram_man_reset.c',
)


def guest32_frontend(relative, text, root):
    """Source-validated frontend spelling/declaration corrections, still ARM32.

    No LP64 structure or algorithm adaptations are admitted to the guest input.
    Clang VFS keeps the original paths and ownership while these deterministic
    build-directory files repair mismatched declarations and finite ARM forms.
    """
    if relative in GUEST32_PRISTINE_COMPAT:
        return apply_pristine_compat(relative, text)
    if relative in PRIVATE_FUNCTIONS or any(relative==v[0] for v in PRIVATE_FUNCTIONS.values()):
        return private_declarations(relative,text)
    if relative in ('lib/NitroSDK/src/os/os_alarm_before_handler.c',
                    'lib/NitroSDK/src/os/os_alarm_after_handler.c'):
        # The original build compiles these identical sources, then partitions
        # the ELF payloads. Reproduce that ownership before Clang emits IR.
        # Function bodies remain byte-for-byte original in their sole owner.
        import ast
        directory = root/'tools/alarm-partition'
        profile = json.loads((directory/'profile.json').read_text())
        role = 'prefix' if relative.endswith('before_handler.c') else 'suffix'
        proof = profile['roles'][role]
        if proof['source'] != relative or hashlib.sha256(text.encode()).hexdigest() != proof['sha256']:
            raise ValueError('Original alarm partition source changed')
        partition = (directory/'partition.py').read_text()
        if hashlib.sha256(partition.encode()).hexdigest() != profile['modules']['partition.py']:
            raise ValueError('Original alarm partition implementation changed')
        tree = ast.parse(partition)
        names = next(ast.literal_eval(node.value) for node in tree.body
                     if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id=='EXPECTED' for t in node.targets))
        if len(names)!=9 or names[-1]!='OSi_ArrangeTimer':
            raise ValueError('Original alarm partition boundary changed')
        for name in names:
            match = re.search(r'(?m)^\w[^\n;{}]*\b'+re.escape(name)+r'\([^\n;{}]*\) \{', text)
            if not match: raise ValueError('Original alarm function changed: '+name)
            if (name == names[-1]) == (role == 'suffix'): continue
            begin = text.index('{', match.start()); end = begin+1; depth = 1
            while depth:
                depth += (text[end]=='{')-(text[end]=='}');end += 1
            body=text[begin:end]
            text=text[:begin]+';'+('\n'*body.count('\n'))+text[end:]
        if role=='suffix':
            text=replace(text,'u16 OSi_UseAlarm = FALSE;', 'extern u16 OSi_UseAlarm;')
            text=replace(text,'struct OSiAlarmQueue OSi_AlarmQueue;', 'extern struct OSiAlarmQueue OSi_AlarmQueue;')
        return text
    if relative == 'src/comm_state.c':
        # ARM32 uses the original SDK headers, which do not supply libntr's
        # MATHRandContext32 typedef. Retain its original local declaration and
        # pointer arithmetic; only the reconstructed const-array assignment
        # requires a frontend spelling correction.
        return replace(text,
            "    void (*const linkedStates[3])(void);\n    ARRAY_ASSIGN(linkedStates, gCommLinkedStates);",
            "    void (*const *linkedStates)(void) = gCommLinkedStates;")
    if relative == 'lib/include/nitro/os/thread.h':
        original = (root/'lib/NitroSDK/src/os/os_thread.c').read_text()
        if original.count('static void OSi_InsertLinkToQueue(OSThreadQueue *queue, OSThread *thread) {') != 1:
            raise ValueError('Original OS private queue helper changed')
        return drop(text, 'void OSi_InsertLinkToQueue(OSThreadQueue *queue, OSThread *thread);')
    if relative == 'lib/include/nitro/os/context.h':
        text=replace(text,'BOOL OS_SaveContext(register OSContext *context);',
                     '__attribute__((returns_twice)) BOOL OS_SaveContext(register OSContext *context);')
        return replace(text,'void OS_LoadContext(register OSContext *context);',
                       '__attribute__((noreturn)) void OS_LoadContext(register OSContext *context);')
    for source,name,lock in (('lib/NitroSDK/src/mic.c','MicWaitBusy','gMicLock'),
                             ('lib/NitroSDK/src/rtc/rtc_api.c','RtcWaitBusy','gRtcLock')):
        if relative==source:
            before=('asm void '+name+'(void) {\n    ldr r12, ='+lock+'\n@wait:\n'
                    '    ldr r0, [r12]\n    cmp r0, #1\n    beq @wait\n    bx lr\n}')
            after=('void '+name+'(void) {\n    /* Original ldr/cmp/beq loop; each read remains volatile. */\n'
                   '    while (*(volatile u32 *)&'+lock+' == 1) {}\n}')
            return replace(text,before,after)
    if relative == 'lib/src/nitrocrypto_rc4_fast.c':
        return rc4_guest32(text)
    if relative == "lib/libVCT/src/vct_audio_send.c":
        text = apply_pristine_compat(relative, text)
    spec = json.loads((Path(__file__).resolve().parents[1]/'compiler/guest32/sdk_asm_adaptations.json').read_text())
    for record in spec['adaptations']:
        if record['source'] != 'upstream/pokeheartgold/'+relative:
            continue
        if hashlib.sha256(text.encode()).hexdigest() != record['sha256']:
            raise ValueError('Original finite ARM adaptation source changed: '+relative)
        for replacement in record['replacements']:
            text = replace(text, replacement['original'], replacement['adapted'])
        if hashlib.sha256(text.encode()).hexdigest() != record['adapted_sha256']:
            raise ValueError('Finite ARM adaptation output changed: '+relative)
        return text
    raise ValueError('Unapproved guest32 frontend adaptation: '+relative)



def adapt_dwc_nas_native_allocation(text):
    """Adapt only the five original NAS allocation-size references."""
    changes = {
        "DWC_Alloc(4, 7712)": (1, "DWC_Alloc(4, sizeof(NetAuthWork))"),
        "MI_CpuFill8(allocated, 0, 7712)": (1, "MI_CpuFill8(allocated, 0, sizeof(NetAuthWork))"),
        "DWC_Free(4, gDwcNasLoginWork, 7712)": (3, "DWC_Free(4, gDwcNasLoginWork, sizeof(NetAuthWork))"),
    }
    for old, (expected, new) in changes.items():
        count = text.count(old)
        if count != expected:
            raise ValueError(
                f"NAS source contract changed: {old}: "
                f"expected {expected}, found {count}"
            )
        text = text.replace(old, new)
    return text


def audit(root):
    paths = (set(OVERLAY_NATIVE_SOURCES) | set(MAIN_NATIVE_SOURCES) | set(coordinated.SOURCES)
             | set(coordinated.HEADER_ROUTES) | set(PRISTINE_COMPAT) | set(BATTLE_CALLBACK_HEADERS))
    records, failures = {}, {}
    for relative in sorted(paths):
        try:
            original = (root / relative).read_text()
            result = adapt(relative, original, root)
            if result != adapt(relative, original, root):
                raise ValueError('Non-deterministic adaptation')
            records[relative] = dict(input_sha256=hashlib.sha256(original.encode()).hexdigest(),
                                     output_sha256=hashlib.sha256(result.encode()).hexdigest())
        except (ValueError, OSError) as error:
            failures[relative] = str(error)
    return dict(records=records, failures=failures)


def render(root, source, kind):
    """Render one declared original without publishing or touching its output."""
    return render_resolved(root.resolve(),source.resolve(),kind)


def render_resolved(root,source,kind):
    """Batch entry: paths were already canonicalized and ownership-checked."""
    relative = source.relative_to(root).as_posix()
    original = source.read_text()
    if kind == "native":
        result = adapt(relative, original, root)
    elif kind == 'guest32-frontend':
        result = guest32_frontend(relative, original, root)
    elif kind == "coordinated-msl":
        result = coordinated.runtime_source(relative, original)
    else:
        result = asset_types(kind, original, source)
    return f'#line 1 {json.dumps(str(source), ensure_ascii=False)}\n' + result


OVERLAY_NATIVE_SOURCES += ('src/wifi_plaza/wifi_plaza_apps.c',)
OVERLAY_NATIVE_SOURCES += ('lib/NitroDWC/src/http_request.c',)
OVERLAY_NATIVE_SOURCES += ('src/chat/chat_socket.c',)
OVERLAY_NATIVE_SOURCES += ("src/chat/chat_main.c", "src/chat/chat_channel.c")
OVERLAY_NATIVE_SOURCES += ('src/lobby/lobby_chat_add_channel.cpp',)
OVERLAY_NATIVE_SOURCES += ('src/lobby/ppw_lobby_players_all_have_profiles.cpp',)


if 'src/wifi_plaza/wifi_plaza_models.c' not in OVERLAY_NATIVE_SOURCES:
    OVERLAY_NATIVE_SOURCES += ('src/wifi_plaza/wifi_plaza_models.c',)


if 'src/wifi_plaza/wifi_plaza_room.c' not in OVERLAY_NATIVE_SOURCES:
    OVERLAY_NATIVE_SOURCES += ('src/wifi_plaza/wifi_plaza_room.c',)

def hg_adapt_before_subchannel(relative, text, root):
    result = hg_adapt_inner(relative, text, root)
    if relative == 'src/wifi_plaza/wifi_plaza_instrument.c':
        for old, new in [('(WiFiPlazaInstrumentTween *)((u8 *)effect + 0x968 + offset)', '&effect->work.shower.tweens[index]'), ('(WiFiPlazaInstrumentTween *)(0x968 + (u32)effect + offset)', '&effect->work.shower.tweens[index]')]:
            if result.count(old) != 1:
                raise ValueError('Instrument ABI source drift')
            result = result.replace(old, new)
    return result


# HG_CANONICAL_SUBCHANNEL_ABI
def hg_adapt_before_message(relative, text, root):
    if relative == 'src/lobby/ppw_lobby_leave_sub_channel.cpp':
        if hashlib.sha256(text.encode()).hexdigest() != '0f31e5db9ceb99c94f65cc7039bf2d708992d3f7c4dac64d04d88155ff10bdf8':
            raise ValueError('Subchannel source drift')
        return '\n#include <nitro/types.h>\n#include "ppw_lobby_work.h"\n#include "lobby_string.h"\n#include <nitro/code32.h>\n\nextern "C" enum PPWLobbyResult LobbyChat_LeaveChannel(const char *);\n\nextern "C" enum PPWLobbyResult PPW_LobbyLeaveSubChannel(void) {\n    PPWLobbyWork *work = gPPWLobbyWork;\n\n    if (!work)\n        return PPW_LOBBY_RESULT_ERROR_STATE;\n\n    if (work->state == PPW_LOBBY_STATE_ERROR)\n        return PPW_LOBBY_RESULT_ERROR_CONDITION;\n\n    if (work->state != PPW_LOBBY_STATE_READY)\n        return PPW_LOBBY_RESULT_ERROR_STATE;\n\n    if (work->subChannel.kind == PPW_LOBBY_CHANNEL_KIND_INVALID)\n        return PPW_LOBBY_RESULT_ERROR_STATE;\n\n    Str name;\n    PPWLobbyChannel_GetName(&name, &work->subChannel);\n\n    PPWLobbyResult result = LobbyChat_LeaveChannel(name.c_str());\n\n    work = gPPWLobbyWork;\n    PPWLobbyError error = PPWLobbyErrorMap().Map(result);\n\n    if (error != PPW_LOBBY_ERROR_NONE) {\n        work->error = error;\n        work->state = PPW_LOBBY_STATE_ERROR;\n    }\n\n    LobbyString_Destroy(&name);\n\n    work = gPPWLobbyWork;\n    work->subChannel.kind = PPW_LOBBY_CHANNEL_KIND_INVALID;\n    LobbyString_AssignCStr(&work->subChannel.name, "");\n    work->subChannel.usersEnumerated = FALSE;\n    work->subChannel.modeReady = FALSE;\n\n    PPWLobbyPlayer *self = &work->players.self;\n    self->systemProfileChanged = FALSE;\n\n    if (self->systemProfile.channel != PPW_LOBBY_CHANNEL_KIND_INVALID) {\n        self->systemProfile.channel = PPW_LOBBY_CHANNEL_KIND_INVALID;\n        self->systemProfileChanged = TRUE;\n    }\n\n    self->systemProfileReceived = TRUE;\n\n    return PPW_LOBBY_RESULT_SUCCESS;\n}\n'
    result = hg_adapt_before_subchannel(relative, text, root)
    if relative == 'src/lobby/ppw_lobby.cpp':
        old = '            ((PlayerView *)&w->players.self)->systemProfile.changed = FALSE;\n            SystemProfile info;\n            info = ((PlayerView *)&w->players.self)->systemProfile.profile;\n            info.channel = kind;\n            SystemProfileEntry e(info);\n            const SystemProfile &ni = e.profile;\n            if (!(((PlayerView *)&w->players.self)->systemProfile.profile == ni)) {\n                ((PlayerView *)&w->players.self)->systemProfile.Assign(ni);\n            }\n            ((PlayerView *)&w->players.self)->systemProfileReceived = TRUE;'
        new = '            PPWLobbyPlayer *self = &w->players.self;\n            self->systemProfileChanged = FALSE;\n            if (self->systemProfile.channel != kind) {\n                self->systemProfile.channel = (PPWLobbyChannelKind)kind;\n                self->systemProfileChanged = TRUE;\n            }\n            self->systemProfileReceived = TRUE;'
        if result.count(old) != 1:
            raise ValueError('Subchannel arrival source drift')
        result = result.replace(old, new)
    return result


# HG_PPW_MESSAGE_LAYOUT
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(
    OVERLAY_NATIVE_SOURCES + ('src/lobby/ppw_lobby_parse_message.cpp',)
))

def hg_adapt_before_footprint(relative, text, root):
    if relative == 'src/lobby/ppw_lobby_parse_message.cpp':
        if hashlib.sha256(text.encode()).hexdigest() != 'bd9819b5d90688f629b10a1beaf690ee1e64e25a0736c75ca512a2ad2432778f':
            raise ValueError("Message parser source drift")
        if text.count("    long value;") != 1:
            raise ValueError("Message parser layout drift")
        text = text.replace("    long value;", "    s32 value;")
        anchor = "extern \"C\" Str *LobbyString_InitFromCStr"
        assert text.count(anchor) == 1
        text = text.replace(anchor,
            'static_assert(__builtin_offsetof(Out, payload) == 24, "PPW payload offset");\n'
            'static_assert(sizeof(Out) == 40, "PPW native message size");\n'
            + anchor)
        return text
    return hg_adapt_before_message(relative, text, root)


# HG_FOOTPRINT_STAMP_NATIVE_ABI
OVERLAY_NATIVE_SOURCES = tuple(dict.fromkeys(
    OVERLAY_NATIVE_SOURCES + ('src/application/footprint_stamp.c',)
))

def adapt(relative, text, root):
    if relative == 'src/sys_task_api.c':
        old = '    return SysTaskQueue_InsertTask(gSystem.vblankTaskQueue, func, data, priority);'
        new = '''    SysTaskQueue *queue = gSystem.vblankTaskQueue;
    /* Native reads can enqueue an entire map before a wall-clock VBlank.
     * Apply backpressure at capacity so pending one-shot uploads get their
     * frame boundary before the next producer uses the original fixed pool.
     * Never recursively dispatch from a running VBlank task. A genuinely
     * full pool of persistent tasks retains the original NULL result. */
    if (queue->activeCount == queue->limit && !OS_GetCpsrIrq()
        && queue->runningTask == &queue->headSentinel) {
        OS_WaitIrq(TRUE, OS_IE_V_BLANK);
    }
    return SysTaskQueue_InsertTask(queue, func, data, priority);'''
        return replace(text, old, new)
    if relative == 'src/application/footprint_stamp.c':
        if hashlib.sha256(text.encode()).hexdigest() != '17d625cb76219c1a8c44bb31ab3a12e3c9ccb8920d0fcc51a27826e49eccd8b0':
            raise ValueError("Original Footprint Stamp source drift")
        for old, new, count in [('u32 vram;', 'uintptr_t vram;', 1), ('slot = (FootprintStamp *)((u8 *)slot + 4)', 'slot = (FootprintStamp *)((u8 *)slot + sizeof(work->inkSprites[0]))', 1)]:
            if text.count(old) != count:
                raise ValueError("Footprint Stamp ABI source drift: " + old)
            text = text.replace(old, new)
        # HG_FOOTPRINT_CANONICAL_RESOURCES
        for old, new, count in [('file = GfGfxLoader_LoadFromOpenNarc(footprintNarc, species + 3, TRUE, HEAP_ID_125, TRUE);\n        NNS_G2dGetUnpackedCharacterData(file, &charData);', 'file = GfGfxLoader_GetCharDataFromOpenNarc(footprintNarc, species + 3, TRUE, &charData, HEAP_ID_125);\n        GF_ASSERT(file != NULL && charData != NULL);\n        GF_ASSERT(charData->szByte >= 256);', 1), ('file = GfGfxLoader_LoadFromOpenNarc(footprintNarc, mon->species + 3, TRUE, HEAP_ID_125, TRUE);\n        NNS_G2dGetUnpackedCharacterData(file, &charData);', 'file = GfGfxLoader_GetCharDataFromOpenNarc(footprintNarc, mon->species + 3, TRUE, &charData, HEAP_ID_125);\n        GF_ASSERT(file != NULL && charData != NULL);\n        GF_ASSERT(charData->szByte >= 256);', 1), ('file = GfGfxLoader_LoadFromOpenNarc(narc, 16, FALSE, HEAP_ID_125, TRUE);\n        NNS_G2dGetUnpackedCharacterData(file, &charData);', 'file = GfGfxLoader_GetCharDataFromOpenNarc(narc, 16, FALSE, &charData, HEAP_ID_125);\n        GF_ASSERT(file != NULL && charData != NULL);\n        GF_ASSERT(charData->szByte >= 128);', 2), ('    for (i = 0, column = 0, mon = work, slot = work, pltt = unfaded; i < FOOTPRINT_STAMP_PARTY_SLOTS; mon = (FootprintStamp *)((u8 *)mon + sizeof(FootprintStampMon)), slot = (FootprintStamp *)((u8 *)slot + sizeof(work->inkSprites[0])), column += 4, pltt++, faded++, i++) {', '    for (i = 0, column = 0, pltt = unfaded; i < FOOTPRINT_STAMP_PARTY_SLOTS; column += 4, pltt++, faded++, i++) {', 1), ('    FootprintStamp *mon;\n', '', 1), ('    FootprintStamp *slot;\n', '', 1), ('mon->party[0]', 'work->party[i]', 6), ('slot->inkSprites[0]', 'work->inkSprites[i]', 1), ('slot->slotSprites[0]', 'work->slotSprites[i]', 1), ('slot->footprintSprites[0]', 'work->footprintSprites[i]', 2)]:
            if text.count(old) != count:
                raise ValueError("Footprint source drift: " + old)
            text = text.replace(old, new)
        if "NNS_G2dGetUnpackedCharacterData(" in text:
            raise ValueError("Unadapted Footprint NCGR consumer")
        return "#include <stdint.h>\n" + text

    result = hg_adapt_before_footprint(relative, text, root)

    # HG_INSTRUMENT_MODEL_INSTANCE_ABI
    if relative == 'src/wifi_plaza/wifi_plaza_instrument.c':
        old = '(ModelInstance *)((u8 *)effect + 0xC + index * sizeof(ModelInstance))'
        new = '&effect->models[index]'
        if result.count(old) != 3:
            raise ValueError("Instrument model instance source drift")
        result = result.replace(old, new)

        # HG_INSTRUMENT_EFFECT_ARRAY_ABI
        for old, new, count in [('    WiFiPlazaInstrumentEffect *descView = (WiFiPlazaInstrumentEffect *)((u8 *)effect + 4);\n', '', 1), (', descView = (WiFiPlazaInstrumentEffect *)((u8 *)descView + 4)', '', 1), ('                    WiFiPlazaInstrumentEffect *fadeView = (WiFiPlazaInstrumentEffect *)((u8 *)effect + (i - 1) * 4);\n', '', 1), ('descView->descs[0]', 'effect->descs[i]', 2), ('fadeView->work.fade.fade[0]', 'effect->work.fade.fade[i - 1]', 3), ('        u8 *tweenBytes = (u8 *)burst + 8;\n', '', 1), ('        u8 *modelBytes = (u8 *)burst;\n', '', 1), ('(WiFiPlazaInstrumentTween *)tweenBytes', '&burst->tweens[i]', 1), ('*(ModelInstance **)(modelBytes + 0xD8)', 'burst->models[i]', 1), ('            tweenBytes += sizeof(WiFiPlazaInstrumentTween);\n', '', 1), ('            modelBytes += sizeof(ModelInstance *);\n', '', 1)]:
            if result.count(old) != count:
                raise ValueError("Instrument effect source drift: " + old)
            result = result.replace(old, new)

    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--list-overlay-sources", action="store_true")
    parser.add_argument("--list-main-sources", action="store_true")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--kind", default="native")
    args = parser.parse_args()
    if args.list_main_sources:
        print(";".join(MAIN_NATIVE_SOURCES))
        return
    if args.list_overlay_sources:
        print(";".join(OVERLAY_NATIVE_SOURCES))
        return
    if args.audit:
        if args.root is None or args.output is None:
            parser.error("--root and --output are required for audit")
        if args.output.resolve().is_relative_to(args.root.resolve()):
            parser.error("Audit output must not overwrite original upstream files")
        report = audit(args.root.resolve())
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + '\n')
        print(f"Native source audit: {len(report['records'])} passed, {len(report['failures'])} failed")
        for relative, error in report['failures'].items():
            print(relative + ': ' + error)
        raise SystemExit(bool(report['failures']))
    if args.root is None or args.input is None or args.output is None:
        parser.error("--root, --input and --output are required for generation")
    root, source = args.root.resolve(), args.input.resolve()
    source.relative_to(root)  # Every adaptation must come from the original tree.
    if args.output.resolve().is_relative_to(root):
        raise ValueError("Native outputs must not overwrite original upstream files")
    write_if_changed(args.output, render(root, source, args.kind))


OVERLAY_NATIVE_SOURCES += ('src/lobby/lobby_event_deque_assign.cpp',)

if __name__ == "__main__":
    main()
