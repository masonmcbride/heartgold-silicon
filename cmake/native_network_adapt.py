"""Bounded SOC transport substitutions; original protocol algorithms stay owned."""
import hashlib
import re

PINS = {
    'lib/NitroWiFi/src/soc.c': '1bc63b2311035d84a0ed06db2910ad4f735a6e8990952a0dd638132d3b7e7514',
    'lib/NitroWiFi/src/soc_inet.c': 'f96a2cce2d0559a931a6c898e5f85e1a4cf80a6574467efccaf17f7cdb60d897',
    'lib/NitroWiFi/src/soc_gethostbyname.c': '337e9315dce7093746baeb19bde704eee4a9ca13348c3b204c6345a4c7bcbcfd',
}
ACCESS_PINS = {
    'lib/NitroDWC/src/ap_connect_control.c': '232d1850ab8e956a77926dd4ebe4214ad1e236766156ba8712431b8c2d096ff5',
    'lib/NitroWiFi/src/wcm.c': 'ba809f54bee69a10f819a03e0bffc35902f4aba89af6ac9e80caa175a4555922',
}
HTTP_SOURCE = 'lib/NitroDWC/src/auth_http.c'
HTTP_PIN = '3538ce8a29467af7c13ddea6542805b2396bc2907173244e0f84e07e38a3100a'


def body(text, name, replacement):
    matches = list(re.finditer(r'(?m)^\w+[ *]+\b' + name + r'\([^\n]*\) \{', text))
    if len(matches) != 1:
        raise ValueError('Changed native network boundary: ' + name)
    begin = matches[0].end()
    depth, end = 1, begin
    while depth:
        if text[end] == '{': depth += 1
        elif text[end] == '}': depth -= 1
        end += 1
    return text[:begin] + '\n    ' + replacement + '\n' + text[end - 1:]


def adapt(relative, text):
    if hashlib.sha256(text.encode()).hexdigest() != PINS[relative]:
        raise ValueError('Changed original SOC source: ' + relative)
    if relative.endswith('/soc.c'):
        calls = {
            'SOC_Socket': 'return HG_NetSocket(domain, type, protocol);',
            'SOC_Bind': 'if (!address) return -28;\n    HG_NetAddress a; MI_CpuCopy8(address, &a, sizeof(a));\n    return HG_NetBind(socket, &a);',
            'SOC_Connect': 'if (!address) return -28;\n    HG_NetAddress a; MI_CpuCopy8(address, &a, sizeof(a));\n    return HG_NetConnect(socket, &a);',
            'SOC_Recv': 'return HG_NetRecv(socket, buffer, length, flags, NULL);',
            'SOC_RecvFrom': 'HG_NetAddress a;\n    int r = HG_NetRecv(socket, buffer, length, flags, from ? &a : NULL);\n    if (r >= 0 && from) MI_CpuCopy8(&a, from, sizeof(a));\n    return r;',
            'SOC_Send': 'return HG_NetSend(socket, data, length, flags, NULL);',
            'SOC_SendTo': 'HG_NetAddress a;\n    if (to) MI_CpuCopy8(to, &a, sizeof(a));\n    return HG_NetSend(socket, data, length, flags, to ? &a : NULL);',
            'SOC_Shutdown': 'return HG_NetShutdown(socket, how);',
            'SOC_Close': 'return HG_NetClose(socket);',
        }
    elif relative.endswith('/soc_inet.c'):
        calls = {
            'SOC_GetSockName': 'if (!address) return -28;\n    HG_NetAddress a; int r = HG_NetGetSockName(socket, &a);\n    if (r >= 0) MI_CpuCopy8(&a, address, sizeof(a));\n    return r;',
            'SOC_GetHostID': 'return HG_NetHostAddress();',
            'SOC_InetAtoN': 'if (!name || !ip) return 0;\n    return HG_NetParseIPv4(name, ip);',
            'SOC_Listen': 'return HG_NetListen(socket, backlog);',
            'SOC_Accept': 'HG_NetAddress a; int r = HG_NetAccept(socket, address ? &a : NULL);\n    if (r >= 0 && address) MI_CpuCopy8(&a, address, sizeof(a));\n    return r;',
            'SOC_Fcntl': 'return HG_NetFcntl(socket, command, flags);',
            'SOC_Startup': 'if (!config) return -28;\n    gSocState.alloc = config->alloc;\n    gSocState.free = config->free;\n    return HG_NetStart();',
            'SOC_Cleanup': 'HG_NetStop(); return 0;',
            'SOC_Poll': 'if (count > 128 || (count && !fds)) return -28;\n    HG_NetPollFd p[128];\n    if (count) MI_CpuCopy8(fds, p, count * sizeof(*p));\n    int r = HG_NetPoll(p, count, timeout);\n    if (r >= 0 && count) MI_CpuCopy8(p, fds, count * sizeof(*p));\n    return r;',
        }
    else:
        old = '    u32 ip = SOCL_Resolve(name);'
        if text.count(old) != 1: raise ValueError('Changed DNS boundary')
        text = text.replace(old, '    u32 nativeIp;\n    if (HG_NetResolve(name, &nativeIp) < 0) return NULL;\n    u32 ip = Socl_Swap32(nativeIp);')
        calls = {}
    for name, replacement in calls.items():
        text = body(text, name, replacement)
    return ('#include "wireless/native_network.h"\n' + text +
            '\n_Static_assert(sizeof(SocAddress) == sizeof(HG_NetAddress), "SOC address representation");\n'
            '_Static_assert(sizeof(SocPollFd) == sizeof(HG_NetPollFd), "SOC poll representation");\n')


def access(relative, original, text):
    if hashlib.sha256(original.encode()).hexdigest() != ACCESS_PINS[relative]:
        raise ValueError('Changed original host-attachment boundary: ' + relative)
    if relative.endswith('/wcm.c'):
        marker = 'int WCM_GetPhase(void) {'
        if text.count(marker) != 1: raise ValueError('Changed WCM phase boundary')
        text = text.replace(marker, marker + '\n    if (HG_NativeACIsActive()) return HG_NativeACPhase();')
    else:
        for name, code in {
            'DWC_AC_Create': 'return param ? HG_NativeACCreate(param->alloc, param->free) : 0;',
            'DWC_AC_Process': 'return HG_NativeACProcess();',
            'DWC_AC_GetStatus': 'return HG_NativeACStatus();',
            'DWC_AC_Destroy': 'return HG_NativeACDestroy();',
            'DWC_AC_GetApType': 'return 255; /* Host attachment has no DS firmware AP slot. */',
            'DWC_AC_GetApSpotInfo': 'return 0; /* No DS hotspot metadata is fabricated. */',
        }.items():
            text = body(text, name, code)
    return '#include "wireless/native_access.h"\n' + text


def http(original, text):
    if hashlib.sha256(original.encode()).hexdigest() != HTTP_PIN:
        raise ValueError('Changed original NAS HTTP transport boundary')
    text = body(text, 'DWCi_Http_Thread', '''
    HG_HttpResponse received = {0};
    unsigned timeout = http->params.timeout > 0 ? (unsigned)http->params.timeout : 60000;
    int result = HG_HttpFetch(http->params.url, http->request.buffer, timeout,
                             HG_NasHttpContinue, http, &received);
    if (result) { http->result = result; return; }
    NasHttpBuffer *buffer = &http->response;
    if (!buffer->buffer || received.size >= (size_t)buffer->size) {
        HG_HttpResponseFree(&received); http->result = 4; return;
    }
    MI_CpuCopy8(received.bytes, buffer->buffer, (u32)received.size);
    buffer->pos = buffer->buffer + received.size;
    *buffer->pos = 0;
    HG_HttpResponseFree(&received);
    DWCi_Http_CheckContentLength(http);
    http->result = 8;
    ''')
    return ('#include "wireless/native_http.h"\nstatic int HG_NasHttpContinue(void *context);\n' +
            text + '\nstatic int HG_NasHttpContinue(void *context) { return DWCi_Http_CheckAbort(context); }\n')


def auth_fields(result, replace):
    for address, offset in (('0x27ffe0c', '0xC'), ('0x27ffe10', '0x10')):
        result = replace(result, f'*(volatile u8 *){address}',
                         f'*((volatile u8 *)HW_ROM_HEADER_BUF + {offset})')
        result = replace(result, f'(void *){address}',
                         f'((const u8 *)HW_ROM_HEADER_BUF + {offset})')
    result = replace(result, '    s32 source;', '    uintptr_t source;')
    result = replace(result, 'source = (s32)mac;', 'source = (uintptr_t)mac;')
    result = replace(result, 'OS_SNPrintf(out, 14, sFmt_Uint64, a, b);',
                     'OS_SNPrintf(out, 14, sFmt_Uint64, ((u64)b << 32) | a);', count=2)
    result = replace(result, '(((u32)block + 31) & ~31u)',
                     '(((uintptr_t)block + 31) & ~(uintptr_t)31)', count=2)
    first = '    ap = WCM_GetApMacAddress();'
    last = '    {\n        unsigned strength = DWC_AC_GetApType();'
    begin, end = result.index(first), result.index(last)
    result = result[:begin] + '''    /* Host attachment has no DS radio association. Leave the optional BSSID
     * empty rather than inventing an access point; NAS decides acceptance. */
    if (!HG_NetIsStarted() || !HG_NetHostAddress()) {
        OS_RestoreInterrupts(irq);
        return 0;
    }
''' + result[end:]
    first = '    essid = WCM_GetApEssid(&essidLen);'
    last = '    DWC_AC_GetApSpotInfo(out + 114);'
    begin, end = result.index(first), result.index(last)
    result = result[:begin] + '    /* No DS ESSID is available on the host socket transport. */\n' + result[end:]
    result = '#include <stdint.h>\n#include "wireless/native_network.h"\n' + result
    return result
