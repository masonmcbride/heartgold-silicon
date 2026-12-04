"""Host-selectable fade duration; retain original fade lifecycle and effects."""
import hashlib
from pathlib import Path

SOURCE = 'src/screen_fade.c'
SHA256 = '5472e70179c7d2227ce7d325300a920fedf48842ed0fe4a3bccae30883c6dc5e'


def adapt(text):
    if hashlib.sha256(text.encode()).hexdigest() != SHA256:
        raise ValueError('Screen fade source drift')
    signature = 'static void ScreenFade_Init(ScreenFade *fade, u32 type, int steps, int framesPerStep, enum ScreenFadeState state, void *effect, int screen, WindowRegisterQueue *regQueue, FadeBlankPair *blankPair, enum HeapID heapId, u16 color) {'
    if text.count(signature) != 1:
        raise ValueError('Screen fade entry drift')
    header = Path(__file__).resolve().parents[2] / 'hardware_drivers/os/transition_policy.h'
    return '#include "' + str(header) + '"\n' + text.replace(signature, signature + '\n    HG_TransitionTiming(type, &steps, &framesPerStep);', 1)
