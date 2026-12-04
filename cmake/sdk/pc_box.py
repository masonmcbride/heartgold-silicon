"""Bounded native resource ownership for the original PC-box thumbnail paths."""
import hashlib

SPRITES = 'src/application/pc_box/pc_box_sprites.c'
SOURCE_SHA256 = 'f1b20fae870818e0d1bb7e813d5ddda32a21379870ece8d2c122940a4a6622fc'


TEXT = 'src/application/pc_box/pc_box_text.c'
TEXT_SHA256 = '9eb994a10f30d8c8bd5476367596d5b1e8e711211debcff9fbf5d212855ceb03'


STATES = 'src/application/pc_box/pc_box_states.c'
STATES_SHA256 = '3d1af94f245e63aaeabbbd4057b62110be9cc7762610f3ac943010f17c97d91e'


def adapt(text, relative=SPRITES):
    if relative == STATES:
        if hashlib.sha256(text.encode()).hexdigest() != STATES_SHA256:
            raise ValueError('PC box state source drift')
        old = "        PCBox_PickUpTrayMon(work, work->moveFromSlot);\n        row = 0;\n        work->moveWithButtons = row;"
        new = "        enum PCBoxState next = PCBox_PickUpTrayMon(work, work->moveFromSlot);\n        work->moveWithButtons = 0;\n        return next;"
        if text.count(old) != 1:
            raise ValueError('PC box tray state source drift')
        return text.replace(old, new, 1)
    expected = TEXT_SHA256 if relative == TEXT else SOURCE_SHA256
    if hashlib.sha256(text.encode()).hexdigest() != expected:
        raise ValueError('PC box sprite source drift')
    if relative == TEXT:
        if text.count('(void *)mon.raw') != 3:
            raise ValueError('PC box monster pointer source drift')
        return text.replace('(void *)mon.raw', 'mon.ptr')
    changes = (
        ('    narcBuf = AllocAtEndAndReadWholeNarcMemberByIdPair(NARC_a_0_1_9, 0x4a, HEAP_ID_10);\n'
         '    NNS_G2dGetUnpackedCharacterData(narcBuf, &charData);',
         '    narcBuf = GfGfxLoader_GetCharData(NARC_a_0_1_9, 0x4a, FALSE, &charData, HEAP_ID_10);\n'
         '    if (!narcBuf || !charData || charData->szByte < 0x240) __builtin_trap();'),
        ('    void *allocation = AllocAtEndAndReadWholeNarcMemberByIdPair(NARC_a_0_1_9, 70, HEAP_ID_10);\n\n'
         '    NNS_G2dGetUnpackedCharacterData(allocation, &charData);',
         '    void *allocation = GfGfxLoader_GetCharData(NARC_a_0_1_9, 70, FALSE, &charData, HEAP_ID_10);\n\n'
         '    if (!allocation || !charData || charData->szByte < 0x400) __builtin_trap();'),
    )
    for old,new in changes:
        if text.count(old) != 1:
            raise ValueError('PC box thumbnail loader drift')
        text = text.replace(old,new,1)
    return text
