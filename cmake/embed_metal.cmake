# Embed the canonical build's compiled library; no runtime file lookup or compiler.
file(READ "${INPUT}" hg_library HEX)
string(REGEX REPLACE "([0-9a-f][0-9a-f])" "0x\\1," hg_library "${hg_library}")
file(WRITE "${OUTPUT}" "/* Generated Metal library. */\n#pragma once\nstatic const unsigned char hg_metal_library[] = {${hg_library}};\n")
