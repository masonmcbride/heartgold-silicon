"""Event-timed audio reconstruction with the pinned channel-format correction."""

def event_timed(text):
    def replace(old, new, count=1):
        nonlocal text
        if text.count(old) != count:
            raise ValueError('Audio renderer source drift: ' + old)
        text = text.replace(old, new)

    replace('    while(blip_samples_avail(s_BlipLeft) < len / 4) {', '''    while(blip_samples_avail(s_BlipLeft) < len / 4) {
        // Preserve the sequencer and decoder, but observe every channel tick.
        // Stop exactly at the reconstruction frame boundary as well.
        u32 cycles = 512;
        if (cycles > 512 * 128 - s_blipTimer)
            cycles = 512 * 128 - s_blipTimer;
        for (int ch = 0; ch < 16; ++ch) {
            if (!(s_SIM_sndcnt[ch] & (1u << 31))) continue;
            u32 until = 0x10000u - (u32)s_SIM_internalSoundTimer[ch];
            if (until == 0 || until > 0x10000u) until = 1;
            if (until < cycles) cycles = until;
        }''')
    for channel in ('0', '1', '2', '3', 'chNo'):
        replace('SIM_Audio_RunChannel(512, ' + channel + ')',
                'SIM_Audio_RunChannel(cycles, ' + channel + ')')
    replace('s_blipTimer += 512;', 's_blipTimer += cycles;')
    return '// Generated enhanced renderer; original sequencer/envelopes unchanged.\n' + text


def enhanced(source):
    text=event_timed(source)
    old="(s_SIM_sndcnt[chNo]>>29)&0x3 == 3"
    new="((s_SIM_sndcnt[chNo]>>29)&0x3) == 3"
    if old in text:return text.replace(old,new)
    if new not in text:raise RuntimeError("Audio format expression not found")
    return text
