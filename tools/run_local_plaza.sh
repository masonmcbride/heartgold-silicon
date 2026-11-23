#!/bin/bash
# Native HeartGold launcher with external CaseSignal authorization.
# Start tools/local_wfc_server.py separately for NAS, GameSpy GP and QR2.
set -euo pipefail
project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_root"
auth_config="$project_root/local-runtime/casesignal-plaza-auth.json"
if [[ ! -f "$auth_config" ]]; then
    echo 'Configure the local authorization client first: python3 tools/setup_local_plaza_auth.py' >&2
    exit 1
fi
if ! curl -fsS --max-time 3 http://127.0.0.1:5076/health >/dev/null; then
    echo 'Start CaseSignal locally on port 5076 before launching the game.' >&2
    exit 1
fi
working_save="$project_root/local-runtime/heartgold_wifi_unlock_native_crc_fixed.nds.sav"
test_save="$project_root/local-runtime/casesignal-plaza.nds.sav"
if [[ -e "$test_save" && "$test_save" -ef "$working_save" ]]; then
    echo 'The test save must be separate from the protected working save.' >&2
    exit 1
fi
if [[ ! -e "$test_save" ]]; then cp "$working_save" "$test_save"; fi
export HEARTGOLD_WFC_BACKEND=local
export HEARTGOLD_LOCAL_AUTH_CONFIG="$auth_config"
export HEARTGOLD_SAVE="$test_save"
export HEARTGOLD_FIRMWARE="$project_root/local-runtime/wvr_plaza_firmware.bin"
export HEARTGOLD_CARTRIDGE="$project_root/local-runtime/source-cartridge.nds"
exec "$project_root/build/game/heartgold"
