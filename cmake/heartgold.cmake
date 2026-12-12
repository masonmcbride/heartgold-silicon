set(hg_cmake_dir "${CMAKE_CURRENT_LIST_DIR}")

# All Python regressions use the selected interpreter and source test directory.
function(hg_python_test name script)
    add_test(NAME ${name} COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/${script}" ${ARGN})
endfunction()

macro(hg_platform)
# Original ARM7 loader and native hardware transport.
set(wvr_arm7_source "${PROJECT_BINARY_DIR}/native/wvr-arm7/wvr_arm7.c")
add_custom_command(OUTPUT "${wvr_arm7_source}"
    BYPRODUCTS "${PROJECT_BINARY_DIR}/native/wvr-arm7/wmsp_internal.h"
        "${PROJECT_BINARY_DIR}/native/wvr-arm7/wl_init_layout.h"
    COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/cmake/native_data_ir.py" --task native_wvr_arm7
        "${game_source}/sub/lib/src/wvr_driver.c" "${wvr_arm7_source}"
    DEPENDS "${PROJECT_SOURCE_DIR}/cmake/native_data_ir.py"
        "${game_source}/sub/lib/src/wvr_driver.c"
        "${game_source}/sub/include/wmsp_internal.h"
        "${game_source}/sub/include/wl_internal.h"
    VERBATIM)
target_sources(ntr_sim_state PRIVATE "${wvr_arm7_source}")
target_sources(ntr_sim_state PRIVATE
    "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless/radio/virtual_radio.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless/radio/distribution_station.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless/radio/wifi_mac.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless/radio/wifi_guest32.c")

set_source_files_properties("${wvr_arm7_source}" PROPERTIES
    INCLUDE_DIRECTORIES "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless")
add_executable(test_native_wvr_arm7 tests/test_native_wvr_arm7.c
    hardware_drivers/wireless/wvr_native_adapted.c
    hardware_drivers/wireless/wvr_native_state.c)
target_include_directories(test_native_wvr_arm7 PRIVATE "${PROJECT_BINARY_DIR}/native/wvr-arm7"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless")
target_link_libraries(test_native_wvr_arm7 PRIVATE nitro_sdk)
target_compile_options(test_native_wvr_arm7 PRIVATE -UNDEBUG)
add_dependencies(test_native_wvr_arm7 ntr_sim_state)
add_test(NAME native_wvr_arm7 COMMAND test_native_wvr_arm7)
set_tests_properties(native_wvr_arm7 PROPERTIES TIMEOUT 20)
add_executable(test_native_network tests/test_native_network.c)
target_link_libraries(test_native_network PRIVATE native_host)
target_compile_options(test_native_network PRIVATE -UNDEBUG)
add_test(NAME native_network COMMAND test_native_network)
set_tests_properties(native_network PROPERTIES TIMEOUT 15)
add_executable(test_native_wireless tests/test_native_wireless.c
    hardware_drivers/wireless/wvr_native_adapted.c
    hardware_drivers/wireless/wvr_native_state.c)
target_include_directories(test_native_wireless PRIVATE "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless")
target_link_libraries(test_native_wireless PRIVATE nitro_sdk)
target_compile_options(test_native_wireless PRIVATE -UNDEBUG)
add_test(NAME native_wireless COMMAND test_native_wireless)
set_tests_properties(native_wireless PROPERTIES TIMEOUT 15)
add_executable(test_native_http tests/test_native_http.c)
target_link_libraries(test_native_http PRIVATE native_host)
target_compile_options(test_native_http PRIVATE -UNDEBUG)
add_test(NAME native_http COMMAND test_native_http)
add_executable(local_plaza_join_probe tests/local_plaza_join_probe.c)
target_link_libraries(local_plaza_join_probe PRIVATE native_host)
target_include_directories(local_plaza_join_probe PRIVATE "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless")
add_test(NAME local_plaza_casesignal COMMAND local_plaza_join_probe --casesignal)
set_tests_properties(local_plaza_casesignal PROPERTIES
    ENVIRONMENT "HEARTGOLD_WFC_BACKEND=local;HEARTGOLD_NO_BROWSER=1")
set_tests_properties(native_http PROPERTIES TIMEOUT 20)
hg_python_test(local_plaza_launcher test_local_plaza_launcher.py)
set_tests_properties(local_plaza_launcher PROPERTIES TIMEOUT 30)

# Durable receive-side regressions. These do not establish live WM readiness.
foreach(radio_test IN ITEMS virtual_radio distribution_station wifi_mac)
    add_executable(test_${radio_test} tests/test_${radio_test}.c
        hardware_drivers/wireless/radio/virtual_radio.c
        hardware_drivers/wireless/radio/distribution_station.c
        hardware_drivers/wireless/radio/wifi_mac.c
        hardware_drivers/wireless/radio/wifi_guest32.c)
    target_compile_options(test_${radio_test} PRIVATE -UNDEBUG
        -fsanitize=address,undefined -fno-sanitize-recover=all)
    target_link_options(test_${radio_test} PRIVATE -fsanitize=address,undefined)
    add_test(NAME ${radio_test} COMMAND test_${radio_test})
    set_tests_properties(${radio_test} PROPERTIES
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" TIMEOUT 30)
endforeach()
hg_python_test(radio_distributions test_radio_distribution.py)
foreach(original_test IN ITEMS rx beacon)
    hg_python_test(wireless_original_${original_test} wireless/test_original_${original_test}.py)
    set_tests_properties(wireless_original_${original_test} PROPERTIES
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" TIMEOUT 60)
endforeach()

endmacro()

if(NOT HG_GAME_SOURCES)
    return()
endif()
# main.lsf owns ARM9 source/image membership. SDK code is supplied by libntr;
# overlays and ARM assembly are inventoried, never silently merged into main.
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${game_source}/main.lsf"
    "${game_source}/global.inc" "${game_source}/heartgold.us/main.sha1"
    "${game_source}/soulsilver.us/main.sha1")
set(hg_image_graph_script "${hg_cmake_dir}/native_image_graph.py")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${hg_image_graph_script}"
    "${PROJECT_SOURCE_DIR}/compiler/guest32/catalogue.json")
execute_process(COMMAND "${Python3_EXECUTABLE}" -B "${hg_image_graph_script}"
    --game "${game_source}" --out "${PROJECT_BINARY_DIR}/native-graph"
    COMMAND_ERROR_IS_FATAL ANY)
include("${PROJECT_BINARY_DIR}/native-graph/sources.cmake")

# One guarded transformation, one output per original input. Headers retain their
# original include names; sources retain their original relative path and #line.
set(native_root "${PROJECT_BINARY_DIR}/native")
set(native_script "${hg_cmake_dir}/native_sources.py")
function(native_generate kind input output)
    set(job "{}")
    foreach(field IN ITEMS kind input output)
        string(JSON job SET "${job}" "${field}" "\"${${field}}\"")
    endforeach()
    set(dependencies "[]")
    set(index 0)
    foreach(dependency IN LISTS ARGN)
        string(JSON dependencies SET "${dependencies}" ${index} "\"${dependency}\"")
        math(EXPR index "${index}+1")
    endforeach()
    string(JSON job SET "${job}" dependencies "${dependencies}")
    set_property(GLOBAL APPEND PROPERTY HG_NATIVE_SOURCE_JOBS "${job}")
    set_property(GLOBAL APPEND PROPERTY HG_NATIVE_SOURCE_OUTPUTS "${output}")
    set_property(GLOBAL APPEND PROPERTY HG_NATIVE_SOURCE_INPUTS "${input}" ${ARGN})
    set_source_files_properties("${output}" PROPERTIES GENERATED TRUE)
endfunction()

function(native_finalize)
    get_property(jobs GLOBAL PROPERTY HG_NATIVE_SOURCE_JOBS)
    get_property(outputs GLOBAL PROPERTY HG_NATIVE_SOURCE_OUTPUTS)
    get_property(inputs GLOBAL PROPERTY HG_NATIVE_SOURCE_INPUTS)
    list(REMOVE_DUPLICATES outputs)
    list(REMOVE_DUPLICATES inputs)
    list(JOIN jobs ",\n" records)
    set(records "[${records}]")
    # Recipe files are source inputs, never generated objects. New helpers
    # invalidate the manifest; unchanged configuration preserves its timestamp.
    file(GLOB_RECURSE recipes CONFIGURE_DEPENDS "${hg_cmake_dir}/*.py"
        "${hg_cmake_dir}/*.json" "${hg_cmake_dir}/*.json.gz")
    list(APPEND recipes "${PROJECT_SOURCE_DIR}/compiler/guest32/catalogue.json")
    set(recipe_json "[]")
    set(index 0)
    foreach(recipe IN LISTS recipes)
        string(JSON recipe_json SET "${recipe_json}" ${index} "\"${recipe}\"")
        math(EXPR index "${index}+1")
    endforeach()
    set(manifest "${PROJECT_BINARY_DIR}/native-source-batch/jobs.json")
    file(GENERATE OUTPUT "${manifest}" CONTENT
        "{\"root\":\"${game_source}\",\"binary\":\"${PROJECT_BINARY_DIR}\",\"recipes\":${recipe_json},\"jobs\":${records}}\n")
    # Ninja owns the generated files, not a permanently-dirty phony command.
    # The depfile records auxiliary headers read by guarded transformations.
    set(stamp "${PROJECT_BINARY_DIR}/native-source-batch/complete.stamp")
    set(depfile "${PROJECT_BINARY_DIR}/native-source-batch/inputs.d")
    add_custom_command(OUTPUT "${stamp}" ${outputs}
        COMMAND "${Python3_EXECUTABLE}" -B "${hg_cmake_dir}/native_sources.py" --task native_source_batch
            --manifest "${manifest}" --stamp "${stamp}" --depfile "${depfile}"
        DEPENDS "${manifest}" "${hg_cmake_dir}/native_sources.py"
            ${recipes} ${inputs}
        DEPFILE "${depfile}"
        COMMENT "Preparing changed native sources"
        VERBATIM)
    add_custom_target(heartgold_native_source_preparation DEPENDS "${stamp}" ${outputs})
    # Every root target can consume these generated headers, including custom
    # compilation commands. One owner completes before any consumer starts.
    get_property(targets DIRECTORY PROPERTY BUILDSYSTEM_TARGETS)
    foreach(target IN LISTS targets)
        if(NOT target STREQUAL "heartgold_native_source_preparation")
            add_dependencies("${target}" heartgold_native_source_preparation)
        endif()
    endforeach()
endfunction()
cmake_language(DEFER CALL native_finalize)

execute_process(COMMAND "${Python3_EXECUTABLE}" -B "${native_script}" --list-main-sources
    OUTPUT_VARIABLE native_sources OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
foreach(relative IN LISTS native_sources)
    set(output "${native_root}/${relative}")
    list(FIND game_sources "${game_source}/${relative}" index)
    if(index EQUAL -1)
        message(FATAL_ERROR "Adapted source missing from main.lsf: ${relative}")
    endif()
    native_generate(native "${game_source}/${relative}" "${output}")
    list(REMOVE_AT game_sources ${index})
    list(APPEND game_sources "${output}")
endforeach()

set(native_headers
    lib/include/nnsys/g3d/kernel.h
    include/field/map_prop_render.h
    include/frontier/frontier_script_commands.h
    include/map_object_movement.h include/field_union_chat_marker.h include/map_object_movement_commands_internal.h include/render_model.h include/script.h include/field_ground_dust.h include/encounter.h include/player_avatar_actions.h include/player_avatar_movement.h include/field_footprints.h include/render_animation.h include/field_warp_reset.h include/field_trainer_reveal.h include/field_warp_arrow.h include/field_rock_climb_effect.h include/field_shadow.h include/field_follow_mon_ball.h include/follow_mon.h include/field_tall_grass.h include/field_very_tall_grass.h include/field_unused_billboard_effect.h include/field_reflection.h include/map_object_movement_utilities.h include/field_puddle_splash.h include/field_apricorn_regrowth.h include/union_room_objects.h include/field_hidden_object_cover.h include/field_mud_splash.h include/field_emote_bubble.h include/field_shallow_water_ripple.h include/comm_player_manager_internal.h include/field_system.h include/field/map_object_render_internal.h include/field/apricorn_tree_anim.h include/field/map_object_billboard_motion.h include/field/field_effect_helpers.h include/field/fly_landing_effect.h include/field/map_object_model_list.h include/field/field_move_cut_in.h include/field/field_flash_darkness.h include/field/map_object_render.h include/field/spin_slide.h include/field/map_object_models.h include/field/field_effect_manager_internal.h include/field/field_shaymin_form_change.h include/field_time_events.h include/overlay_01.h include/field_misc_events.h include/spin_trade_flow.h include/npc_trade.h include/get_egg.h include/field_terrain.h include/colosseum_internal.h include/mailbox_app.h include/comm_player_manager.h include/launch_application.h include/wireless_trade_select_mon_internal.h include/union_chat_log.h include/pokeathlon_course_task.h include/script_manager.h include/gymmick_init.h include/bug_contest.h include/magnet_train_ride.h include/save_local_field_data.h include/overlay_02.h include/mart.h include/alph_checks.h include/field_transition_effects.h include/field_move.h include/field_warp_reset_suppress.h include/map_object_manager.h include/spawn_warp_lookup_internal.h include/blackout.h include/map_object_behavior.h include/communication_club_link.h include/field_system_rtc_weather.h include/frontier_field_system.h include/scrcmd.h include/headbutt_tree.h include/overlay_26.h include/money_box.h include/terrain_attributes.h include/map_object_movement_commands.h include/legendary_cinematic_task.h include/overlay_03.h include/field_bgm.h include/frontier_field_support.h include/union_room_talk.h include/union_room_internal.h include/apricorn_tree.h include/union_room.h include/spawn_warp.h include/map_object_movement_utilities_internal.h include/ship_voyage.h include/catching_show.h include/overlay_124.h include/location_backup.h include/overlay_25.h include/vs_recorder_app_internal.h include/gymmick_collision.h include/choose_starter.h include/overlay_04.h include/field_interaction.h include/gear_phone_ring_manager.h include/trainer_card_data.h include/communication_club_link_internal.h include/field_take_photo.h include/global_terminal/global_terminal_app.h include/record_mixing/record_mixing.h include/field/pal_pad_registration.h include/field/encounter_check.h include/field/script_menu.h include/field/door_transition.h include/field/touch_mart_app.h include/field/rock_smash_item.h include/field/warp_spin.h include/field/field_camera_zoom.h include/field/map_load_manager.h include/field/field_control.h include/field/field_camera.h include/field/field_move_effects.h include/field/touchscreen_choice_menu.h include/field/field_bottom_screen.h include/field/signpost.h include/field/field_follow_mon.h include/field/encounter_effect.h include/field/legend_cutscene_camera.h include/field/bottom_screen_app.h include/field/fieldmap.h include/frontier/frontier.h include/application/view_photo.h include/overlay_2/overlay_02_field_utils.h include/overlay_2/event_cutscene.h include/overlay_2/gear_phone_calls.h src/data/fieldmap/script_cmd_table.h include/naming_screen.h include/task.h include/launch_application_internal.h include/party_menu.h include/safari_decoration_task.h include/map_events.h include/frontier_launch.h include/safari_zone_encounters.h include/trade_communication_internal.h include/global_terminal/global_terminal_app_internal.h include/record_mixing/record_mixing_internal.h include/field/overlay116_scene_internal.h include/field/encounter_effect_leaders.h include/field/map_load_manager_internal.h include/frontier/battle_arcade_setup.h include/frontier/battle_tower_setup.h include/frontier/battle_factory_setup.h include/frontier/battle_castle_setup.h include/frontier/battle_hall_setup.h include/application/mailbox_app_internal.h include/application/pokegear/pokegear_internal.h include/battle_transition_task.h include/battle_greeting_task.h include/drawing_session.h include/party_context_menu.h include/oaks_speech.h include/mart_bag_task.h include/game_clear.h include/overlay_94.h include/map_preview_graphic.h include/hatch_egg_task.h include/party_menu_list_items.h include/wifi_club.h include/field_overworld_transition.h include/oaks_speech_internal.h include/party_menu_sprites.h include/field_transition_tasks.h include/touch_save_app.h include/hatch_egg_task_data.h include/alph_puzzle.h include/field_warp_tasks.h include/party_menu_items.h include/field_overworld_restore.h include/start_menu.h include/scrcmd_link_sync.h include/field_use_item.h include/gts/gts_internal.h include/field/weather_manager.h include/application/palpad/palpad_internal.h include/application/apricorn_box/apricorn_box_overlay_internal.h include/application/pokegear/radio/radio_internal.h include/application/pokegear/configure/pokegear_configure_internal.h include/application/pokegear/map/pokegear_map_internal.h include/application/pokegear/phone/phone_internal.h include/hatch_egg_app_internal.h include/bag_view.h include/application/apricorn_box/apricorn_box_screen_internal.h
    include/field_effects.h include/field/field_effect_manager.h include/player_avatar.h include/field_surf_mount.h include/field_emote_mark.h include/map_object_behavior_internal.h include/map_object_follow_internal.h include/map_object_follow.h include/map_object.h
    include/lobby_chat_request.h include/lobby_chat_internal.h
    include/lobby_vector.h
    include/lobby_tree.h include/lobby_chat_manager.h include/ppw_lobby_work.h
    include/overlay45_string_search.h
    include/lobby_sort.h
    include/berry_pots_app_internal.h include/nintendo_wfc_connect_unused.h
    include/wifi_plaza/wifi_plaza_internal.h
    include/wifi_setup/wifi_setup_ui.h
    lib/include/dwc/http_internal.h lib/include/dwc/chat_internal.h
    include/comm_state_internal.h include/orbit_cursor.h include/field/field_fog.h
    include/drawing_session_link_internal.h include/record_mixing/record_mixing_link_internal.h
    include/voice_chat.h lib/include/nitro/os/printf.h lib/include/vct/vct_audio_internal.h
    lib/include/nitro/wm/wm_internal.h lib/include/nitro/os/ownerInfo.h
    lib/include/nnsys/g3d_render_internal.h lib/include/nnsys/snd_internal.h
    lib/include/nnsys/snd/sndarc.h
    lib/include/nnsys/snd_arc_internal.h lib/include/nnsys/snd_arc_strm_internal.h
    lib/include/nnsys/g2d/g2d_CellTransferManager.h lib/NitroDWC/src/tree-iterator4.h)
list(APPEND native_headers
    include/pokemon_types_def.h
    include/mystery_gift.h
    include/battle/battle.h
    include/battle/trainer_ai.h
    include/battle/battle_pokepic_bob.h
    include/battle/battle_terrain.h
    include/battle/battle_022378C0.h
    lib/include/dwc/auth_internal.h
    lib/include/dwc/net_common_internal.h
    include/wifi_setup/wifi_setup_connection_screens.h
    include/application/pokewalker/pokewalker_ir.h
    include/application/pokewalker/pokewalker_ir_internal.h
    lib/include/nitro/card/card_spi_wait_internal.h)
set(header_outputs)
foreach(relative IN LISTS native_headers)
    set(extra)
    if(relative STREQUAL "include/application/pokewalker/pokewalker_ir_internal.h")
        list(APPEND extra "${game_source}/src/application/pokewalker/pokewalker_ir_requests.c")
    endif()
    set(output "${native_root}/${relative}")
    native_generate(native "${game_source}/${relative}" "${output}" ${extra})
    list(APPEND header_outputs "${output}")
endforeach()
add_custom_target(heartgold_native_headers DEPENDS ${header_outputs})

# Exercise the same approved heap-common storage/layout adaptation as the game.
# The allocator remains original; build the registered CTest executable normally.
set_property(TARGET test_heap PROPERTY SOURCES
    "${PROJECT_SOURCE_DIR}/tests/test_heap.c"
    "${native_root}/lib/NitroSystem/src/fnd_expheap.c"
    "${native_root}/lib/NitroSystem/src/fnd_heapcommon.c"
    "${game_source}/lib/NitroSystem/src/fnd_list.c")

# Native overlay identities are derived from the original ARM9 linker manifest.
# Preserve all IDs; never collapse SDK_PORT overlay references to zero.
set(hg_overlay_count 0)
set(hg_overlay_header_text
    "#ifndef HG_NATIVE_OVERLAY_IDS_H\n#define HG_NATIVE_OVERLAY_IDS_H\n#include <cw/function_target.h>\n#include <nitro/fs/file.h>\n#include <nitro/fs/overlay.h>\n#undef FS_OVERLAY_ID\n#define FS_OVERLAY_ID(name) HG_OVERLAY_ID_##name\n")

foreach(hg_name IN LISTS hg_overlay_names)
    if(hg_name MATCHES "^OVY_([0-9]+)$")
        if(NOT "${CMAKE_MATCH_1}" STREQUAL "${hg_overlay_count}")
            message(FATAL_ERROR "Original overlay ID mismatch: ${hg_name}")
        endif()
    endif()

    string(APPEND hg_overlay_header_text
        "#define HG_OVERLAY_ID_${hg_name} ${hg_overlay_count}\n")
    math(EXPR hg_overlay_count "${hg_overlay_count} + 1")
endforeach()

if(NOT hg_overlay_count EQUAL 129)
    message(FATAL_ERROR "Expected 129 original overlays, found ${hg_overlay_count}")
endif()

list(GET hg_overlay_names 36 hg_overlay_36)
list(GET hg_overlay_names 60 hg_overlay_60)
if(NOT hg_overlay_36 STREQUAL "OVY_36"
   OR NOT hg_overlay_60 STREQUAL "intro_title")
    message(FATAL_ERROR "Original boot overlay identities changed")
endif()

string(APPEND hg_overlay_header_text "#endif\n")
set(hg_native_overlay_header
    "${PROJECT_BINARY_DIR}/native/heartgold_overlay_ids.h")
file(MAKE_DIRECTORY "${PROJECT_BINARY_DIR}/native")
if(EXISTS "${hg_native_overlay_header}")
    file(READ "${hg_native_overlay_header}" hg_previous_header)
endif()
if(NOT "${hg_previous_header}" STREQUAL "${hg_overlay_header_text}")
    file(WRITE "${hg_native_overlay_header}" "${hg_overlay_header_text}")
endif()

set(msl_runtime)
foreach(relative IN ITEMS lib/MSL_C/src/msl_strtoul.c lib/MSL_C/src/msl_strtoul_core.c
        lib/MSL_C/src/msl_scanf_string_read.c lib/MSL_C/src/msl_qsort.c
        lib/MSL_C/asm/MSL_Common_ctype.s)
    string(REGEX REPLACE "\\.s$" ".c" native_relative "${relative}")
    set(output "${native_root}/${native_relative}")
    native_generate(coordinated-msl "${game_source}/${relative}" "${output}")
    list(APPEND msl_runtime "${output}")
endforeach()
set(native_hash1 "${native_root}/lib/NitroSDK/src/dgt_hash1.c")
add_custom_command(OUTPUT "${native_hash1}"
    COMMAND "${Python3_EXECUTABLE}" -B
        "${hg_cmake_dir}/native_data_ir.py" --task native_hash1
        --source "${game_source}/lib/NitroSDK/src/dgt_hash.c"
        --asm "${game_source}/lib/asm/nitro_sdk_data.s"
        --output "${native_hash1}"
    COMMAND "${CMAKE_COMMAND}" -E touch_nocreate "${native_hash1}"
    DEPENDS
        "${hg_cmake_dir}/native_data_ir.py"
        "${game_source}/lib/NitroSDK/src/dgt_hash.c"
        "${game_source}/lib/asm/nitro_sdk_data.s"
    VERBATIM)
native_generate(native "${game_source}/lib/src/nitrocrypto_rc4_fast.c"
    "${native_root}/lib/src/nitrocrypto_rc4_fast.c")
add_library(heartgold_runtime STATIC ${msl_runtime}
    "${native_hash1}"
    "${game_source}/lib/NitroWiFi/src/stubsmd5.c"
    "${native_root}/lib/src/nitrocrypto_rc4_fast.c"
    "${game_source}/lib/src/nitrocrypto_rc4_init.c"
    "${game_source}/lib/MSL_C/src/msl_string_extras.c")
target_include_directories(heartgold_runtime PRIVATE "${game_source}/include/library")
add_executable(test_rc4_native "${PROJECT_SOURCE_DIR}/tests/test_rc4_native.c"
    "${native_root}/lib/src/nitrocrypto_rc4_fast.c"
    "${game_source}/lib/src/nitrocrypto_rc4_init.c")
target_include_directories(test_rc4_native PRIVATE "${game_source}/include/library")
target_link_libraries(test_rc4_native PRIVATE nitro_config)
target_compile_options(test_rc4_native PRIVATE -UNDEBUG -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_rc4_native PRIVATE -fsanitize=address,undefined)
add_test(NAME rc4_native COMMAND test_rc4_native)
hg_python_test(vs_recorder_data test_vs_recorder_data.py)
set_tests_properties(vs_recorder_data PROPERTIES
    ENVIRONMENT "HEARTGOLD_TEST_BINARY_DIR=${PROJECT_BINARY_DIR}")
hg_python_test(dwc_socket_storage test_dwc_socket_storage.py)
set_tests_properties(dwc_socket_storage PROPERTIES
    ENVIRONMENT "HEARTGOLD_TEST_BINARY_DIR=${PROJECT_BINARY_DIR}")
hg_python_test(main_menu_storage test_main_menu_storage.py)
set_tests_properties(main_menu_storage PROPERTIES
    ENVIRONMENT "HEARTGOLD_TEST_BINARY_DIR=${PROJECT_BINARY_DIR}")
hg_python_test(system_card_native test_system_card_native.py)
set_tests_properties(system_card_native PROPERTIES
    ENVIRONMENT "HEARTGOLD_TEST_BINARY_DIR=${PROJECT_BINARY_DIR}")
target_compile_options(heartgold_runtime PRIVATE "-iquote${game_source}/include")
target_link_libraries(heartgold_runtime PUBLIC nitro_config PRIVATE ntr_dgt)
target_sources(heartgold_runtime PRIVATE "${PROJECT_SOURCE_DIR}/hardware_drivers/os/svc_crc16.c")
target_link_libraries(heartgold_runtime PRIVATE ntr_math)
add_executable(test_svc_crc16 "${PROJECT_SOURCE_DIR}/tests/test_svc_crc16.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/os/svc_crc16.c"
    "${ntr_source}/libraries/math/src/crc.c")
target_link_libraries(test_svc_crc16 PRIVATE nitro_config)
target_compile_options(test_svc_crc16 PRIVATE -UNDEBUG -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_svc_crc16 PRIVATE -fsanitize=address,undefined)
add_test(NAME svc_crc16 COMMAND test_svc_crc16)
# Original resident MSL assertion and middleware version providers.
target_sources(heartgold_runtime PRIVATE
    "${game_source}/lib/MSL_C/src/msl_assert.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/os/msl_assert_data.S"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/os/middleware_version.S")

target_include_directories(heartgold_runtime PUBLIC "${PROJECT_SOURCE_DIR}/hardware_drivers/os")

# Overlay sources are prepared without merging overlay code into the main image.
execute_process(COMMAND "${Python3_EXECUTABLE}" -B "${native_script}" --list-overlay-sources
    OUTPUT_VARIABLE overlay_native_sources OUTPUT_STRIP_TRAILING_WHITESPACE
    COMMAND_ERROR_IS_FATAL ANY)
set(overlay_native_outputs)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${native_script}" "${hg_cmake_dir}/data/catalogue.json.gz")
foreach(relative IN LISTS overlay_native_sources)
    set(output "${native_root}/${relative}")
    list(FIND native_sources "${relative}" native_source_index)
    if(native_source_index EQUAL -1)
        set(extra)
        if(relative STREQUAL "src/application/pokewalker/pokewalker_ir_requests.c")
            list(APPEND extra "${game_source}/include/application/pokewalker/pokewalker_ir_internal.h"
                "${game_source}/src/application/pokewalker/pokewalker_ir_requests.alias-map.json")
        endif()
        native_generate(native "${game_source}/${relative}" "${output}" ${extra})
    endif()
    get_filename_component(original_directory "${game_source}/${relative}" DIRECTORY)
    set_property(SOURCE "${output}" APPEND PROPERTY COMPILE_OPTIONS
        "-iquote${original_directory}")
    list(FIND game_sources "${game_source}/${relative}" index)
    if(NOT index EQUAL -1)
        list(REMOVE_AT game_sources ${index})
        list(APPEND game_sources "${output}")
    endif()
    list(APPEND overlay_native_outputs "${output}")
endforeach()
add_custom_target(heartgold_overlay_native_sources ALL DEPENDS ${overlay_native_outputs})
add_custom_target(heartgold_runtime_sources DEPENDS ${msl_runtime})
add_dependencies(heartgold_runtime heartgold_runtime_sources heartgold_overlay_native_sources)

add_executable(test_coordinated "${PROJECT_SOURCE_DIR}/tests/test_coordinated.c"
    "${PROJECT_SOURCE_DIR}/tests/test_coordinated_cpp.cpp"
    ${msl_runtime}
    "${ntr_source}/libraries/dgt/src/hash2.c"
    "${ntr_source}/libraries/os/src/os_alloc.c"
    "${ntr_source}/libraries/gx/src/g2.c"
    "${native_root}/lib/src/nitrocrypto_rc4.c"
    "${game_source}/lib/src/nitrocrypto_rc4_init.c")
target_include_directories(test_coordinated PRIVATE "${game_source}/include/library")
target_compile_options(test_coordinated PRIVATE "-iquote${native_root}/include" "-iquote${game_source}/include" "-idirafter${game_source}/lib/include")
target_link_libraries(test_coordinated PRIVATE nitro_sdk heartgold_runtime)
target_compile_options(test_coordinated PRIVATE -UNDEBUG -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_coordinated PRIVATE -fsanitize=address,undefined)
add_dependencies(test_coordinated fx_constants heartgold_native_headers heartgold_runtime_sources heartgold_overlay_native_sources)
add_test(NAME coordinated_native COMMAND test_coordinated)
add_executable(test_native_vblank_loading
    "${PROJECT_SOURCE_DIR}/tests/test_native_vblank_loading.cpp"
    "${native_root}/src/sys_task_api.c"
    "${game_source}/src/sys_task.c")
target_link_libraries(test_native_vblank_loading PRIVATE nitro_sdk)
target_compile_definitions(test_native_vblank_loading PRIVATE PM_KEEP_ASSERTS)
target_include_directories(test_native_vblank_loading PRIVATE "${native_root}/lib/include")
add_dependencies(test_native_vblank_loading heartgold_native_headers)
target_compile_options(test_native_vblank_loading PRIVATE -UNDEBUG
    "-iquote${game_source}/include"
    "-idirafter${game_source}/lib/include"
    -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_native_vblank_loading PRIVATE -fsanitize=address,undefined)
add_test(NAME native_vblank_loading COMMAND test_native_vblank_loading)
hg_python_test(lobby_tree_native test_lobby_tree_native.py
    --root "${PROJECT_SOURCE_DIR}" --build "${PROJECT_BINARY_DIR}"
    --compiler "${CMAKE_CXX_COMPILER}")
hg_python_test(lobby_strings_native test_lobby_strings_native.py
    --root "${PROJECT_SOURCE_DIR}" --build "${PROJECT_BINARY_DIR}"
    --compiler "${CMAKE_CXX_COMPILER}")
hg_python_test(lobby_callbacks_native test_lobby_callbacks_native.py
    --root "${PROJECT_SOURCE_DIR}" --build "${PROJECT_BINARY_DIR}"
    --compiler "${CMAKE_CXX_COMPILER}")
hg_python_test(multiboot_native test_mb_native.py
    --root "${PROJECT_SOURCE_DIR}" --build "${PROJECT_BINARY_DIR}" --compiler "${CMAKE_C_COMPILER}")
hg_python_test(lobby_timers_native test_lobby_timers_native.py
    --root "${PROJECT_SOURCE_DIR}" --build "${PROJECT_BINARY_DIR}" --compiler "${CMAKE_CXX_COMPILER}")
hg_python_test(linker_provider_data test_linker_provider_data.py
    --game "${game_source}" --build "${PROJECT_BINARY_DIR}" --compiler "${CMAKE_C_COMPILER}")
add_test(NAME native_source_pipeline COMMAND "${Python3_EXECUTABLE}" -B
    "${hg_cmake_dir}/native_sources.py"
    --audit --root "${game_source}" --output "${PROJECT_BINARY_DIR}/native-source-audit.json")
hg_python_test(native_peerchat_recv test_native_peerchat_recv.py)
hg_python_test(coordinated_sources test_coordinated_sources.py)

# HG_NATIVE_POKE_OVERLAY_UNLOAD_BEGIN
# Preserve the original game source and use the existing guarded
# native-source batch to adapt only its unload lookup.
set(hg_poke_overlay_original "${game_source}/src/poke_overlay.c")
set(hg_poke_overlay_native "${native_root}/src/poke_overlay.c")

list(FIND game_sources "${hg_poke_overlay_original}" hg_poke_overlay_index)
list(FIND game_sources "${hg_poke_overlay_native}" hg_poke_overlay_native_index)

if(hg_poke_overlay_index EQUAL -1 OR
   NOT hg_poke_overlay_native_index EQUAL -1)
    message(FATAL_ERROR
        "Expected exactly one original poke_overlay.c source in heartgold_main")
endif()

native_generate(native
    "${hg_poke_overlay_original}"
    "${hg_poke_overlay_native}")

list(REMOVE_AT game_sources ${hg_poke_overlay_index})
list(INSERT game_sources ${hg_poke_overlay_index}
    "${hg_poke_overlay_native}")

# Quoted includes continue resolving relative to the original directory.
set_property(SOURCE "${hg_poke_overlay_native}" APPEND PROPERTY
    COMPILE_OPTIONS "-iquote${game_source}/src")
# HG_NATIVE_POKE_OVERLAY_UNLOAD_END

add_library(heartgold_main STATIC ${game_sources})
# Resident Wi-Fi storage; original cartridge state is owned by OVY_74.
target_sources(heartgold_main PRIVATE
    "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless/gba_wifi_state.s")

# wifi_constants.cmake
# main.lsf:384 owns wifi_data.o in resident. Only the explicitly verified
# pointer-free records are admitted; this is not a complete-member conversion.
enable_language(ASM)
set(hg_wifi_constants_dir "${PROJECT_BINARY_DIR}/wifi-constants")
set(hg_wifi_constants_script "${hg_cmake_dir}/native_data_ir.py")
set(hg_wifi_constants_source "${hg_wifi_constants_dir}/wifi_constants.S")
add_custom_command(OUTPUT "${hg_wifi_constants_source}" "${hg_wifi_constants_dir}/source.json"
    COMMAND "${Python3_EXECUTABLE}" -B "${hg_wifi_constants_script}" --task native_wifi_constants
        --game "${game_source}" --output "${hg_wifi_constants_source}"
        --report "${hg_wifi_constants_dir}/source.json"
    DEPENDS "${game_source}/lib/asm/wifi_data.s" "${hg_wifi_constants_script}"
        "${hg_cmake_dir}/native_data_ir.py"
        "${hg_cmake_dir}/native_data_ir.py"
    VERBATIM)
add_library(heartgold_wifi_constants OBJECT "${hg_wifi_constants_source}")
add_custom_command(OUTPUT "${hg_wifi_constants_dir}/object.json"
    COMMAND "${Python3_EXECUTABLE}" -B "${hg_wifi_constants_script}" --task native_wifi_constants
        --game "${game_source}" --validate "$<TARGET_OBJECTS:heartgold_wifi_constants>"
        --report "${hg_wifi_constants_dir}/object.json"
    DEPENDS heartgold_wifi_constants $<TARGET_OBJECTS:heartgold_wifi_constants>
        "${hg_wifi_constants_script}" "${game_source}/lib/asm/wifi_data.s"
        "${hg_cmake_dir}/native_data_ir.py"
        "${hg_cmake_dir}/native_data_ir.py"
    VERBATIM)
add_custom_target(heartgold_wifi_constants_verified DEPENDS "${hg_wifi_constants_dir}/object.json")
# Real original resident archive: ordinary game consumers pull these definitions.
target_sources(heartgold_main PRIVATE $<TARGET_OBJECTS:heartgold_wifi_constants>)
add_dependencies(heartgold_main heartgold_wifi_constants_verified)

# wifi_bss_safe.cmake

enable_language(ASM)

set(hg_wifi_bss_dir "${PROJECT_BINARY_DIR}/wifi-bss")
set(hg_wifi_bss_source "${hg_wifi_bss_dir}/safe.S")
set(hg_wifi_bss_driver
    "${hg_cmake_dir}/native_data_ir.py")

add_custom_command(
    OUTPUT "${hg_wifi_bss_source}"
    COMMAND "${Python3_EXECUTABLE}" -B "${hg_wifi_bss_driver}" --task native_wifi_bss_safe
        --game "${game_source}"
        --output "${hg_wifi_bss_source}"
        --report "${hg_wifi_bss_dir}/source.json"
    DEPENDS
        "${game_source}/lib/asm/wifi_bss.s"
        "${hg_wifi_bss_driver}"
        "${hg_cmake_dir}/native_data_ir.py"
    VERBATIM)

add_library(heartgold_wifi_bss_safe OBJECT
    "${hg_wifi_bss_source}")

add_custom_command(
    OUTPUT "${hg_wifi_bss_dir}/object.json"
    COMMAND "${Python3_EXECUTABLE}" -B "${hg_wifi_bss_driver}" --task native_wifi_bss_safe
        --game "${game_source}"
        --output "${hg_wifi_bss_source}"
        --report "${hg_wifi_bss_dir}/object.json"
        --validate "$<TARGET_OBJECTS:heartgold_wifi_bss_safe>"
    DEPENDS
        heartgold_wifi_bss_safe
        $<TARGET_OBJECTS:heartgold_wifi_bss_safe>
        "${hg_wifi_bss_driver}"
    VERBATIM)

add_custom_target(heartgold_wifi_bss_safe_verified
    DEPENDS "${hg_wifi_bss_dir}/object.json")

target_sources(heartgold_main PRIVATE
    $<TARGET_OBJECTS:heartgold_wifi_bss_safe>)

add_dependencies(heartgold_main
    heartgold_wifi_bss_safe_verified)

# Native implementation of the original main-owned VCT packet allocator.
# The generated C retains the original free-list algorithm with ARM64 slot geometry.
# Fail closed if the original or adapted member has already entered game_sources.
list(FIND game_sources
    "${game_source}/lib/libVCT/src/vct_packet_buffer.c" hg_vct_original_index)
list(FIND game_sources
    "${native_root}/lib/libVCT/src/vct_packet_buffer.c" hg_vct_native_index)
if(NOT hg_vct_original_index EQUAL -1 OR NOT hg_vct_native_index EQUAL -1)
    message(FATAL_ERROR "VCT packet allocator already owned by heartgold_main")
endif()
target_sources(heartgold_main PRIVATE
    "${native_root}/lib/libVCT/src/vct_packet_buffer.c")
# Permanent native storage for the two original main-owned VCT BSS members.
# ARM64 structure widths require expanded storage and preserved SSP aliases.
# The Nintendo assembly sources remain unchanged.
target_sources(heartgold_main PRIVATE
    "${PROJECT_SOURCE_DIR}/hardware_drivers/audio/vct_native_bss.S")


# HG_VCT_COMPLETE_NATIVE_C
# Original main-owned VCT C members.
# The packet allocator is registered separately.
# Audio send uses the existing native-source generation rule.
set(hg_vct_other_members
    "lib/libVCT/src/vct_adpcm.c"
    "lib/libVCT/src/vct_audio.c"
    "lib/libVCT/src/vct_audio_queue.c"
    "lib/libVCT/src/vct_audio_send.c"
    "lib/libVCT/src/vct_codec.c"
    "lib/libVCT/src/vct_decoder.c"
    "lib/libVCT/src/vct_fir.c"
    "lib/libVCT/src/vct_main.c"
    "lib/libVCT/src/vct_mix.c"
    "lib/libVCT/src/vct_ssp.c"
    "lib/libVCT/src/vct_vad.c"
)
foreach(hg_vct_member IN LISTS hg_vct_other_members)
    list(FIND game_sources "${game_source}/${hg_vct_member}" hg_vct_original)
    list(FIND game_sources "${native_root}/${hg_vct_member}" hg_vct_native)
    if(NOT hg_vct_original EQUAL -1 OR NOT hg_vct_native EQUAL -1)
        message(FATAL_ERROR "Duplicate main VCT member: ${hg_vct_member}")
    endif()
    if(hg_vct_member STREQUAL "lib/libVCT/src/vct_audio_send.c" OR hg_vct_member STREQUAL "lib/libVCT/src/vct_audio.c" OR hg_vct_member STREQUAL "lib/libVCT/src/vct_fir.c" OR hg_vct_member STREQUAL "lib/libVCT/src/vct_vad.c")
        target_sources(heartgold_main PRIVATE "${native_root}/${hg_vct_member}")
    else()
        target_sources(heartgold_main PRIVATE "${game_source}/${hg_vct_member}")
    endif()
endforeach()

# Native storage for the original main-owned SPL members selected by the graph.
target_sources(heartgold_main PRIVATE
    "${PROJECT_SOURCE_DIR}/hardware_drivers/graphics/native_spl_data.c")

# The SDK_PORT MI manifest has no native MIi_CpuClearFast definition. Translate
# only the original game's ARM routine; never substitute byte-pattern memset.
set(native_mi_clear "${native_root}/lib/NitroSDK/src/mi/mi_clear_fast.c")
native_generate(native-mi-clear-fast
    "${game_source}/lib/NitroSDK/src/mi/mi_memory.c" "${native_mi_clear}")
target_sources(heartgold_runtime PRIVATE "${native_mi_clear}"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/os/msl_arithmetic.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/os/card_spi_host.c")
set(msl_fp_original "${game_source}/lib/MSL_C/src/msl_fp_runtime.c")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${msl_fp_original}")
file(SHA256 "${msl_fp_original}" msl_fp_digest)
if(NOT msl_fp_digest STREQUAL "4772579d74e6406a595ce01ebbbcc45b1f64bf7b7b79833b16b509f591c1dcaa")
    message(FATAL_ERROR "Original MSL arithmetic runtime changed; revalidate native ABI bridges")
endif()
hg_python_test(native_msl_arithmetic test_msl_arithmetic.py
    --build "${PROJECT_BINARY_DIR}" --compiler "${CMAKE_C_COMPILER}")
hg_python_test(pokewalker_native_abi test_pokewalker_native.py
    --build "${PROJECT_BINARY_DIR}" --compiler "${CMAKE_C_COMPILER}")
# Original CARD protocol, with native pointer storage and an explicit physical
# cartridge register boundary. No successful hardware response is synthesized.
foreach(member card_spi_wait card_spi_wait_cycles card_spi_wait_init)
    set(output "${native_root}/lib/NitroSDK/src/card/${member}.c")
    native_generate(native "${game_source}/lib/NitroSDK/src/card/${member}.c" "${output}")
    target_sources(heartgold_runtime PRIVATE "${output}")
endforeach()
set(card_storage "${native_root}/lib/asm/card_spi_storage.c")
native_generate(native-card-spi-storage "${game_source}/lib/asm/nitro_sdk_data.s" "${card_storage}")
target_sources(heartgold_runtime PRIVATE "${card_storage}")
target_include_directories(heartgold_runtime BEFORE PRIVATE "${native_root}/lib/include")
add_dependencies(heartgold_runtime heartgold_native_headers)
# main.lsf:677 assigns the complete original WM request member to resident.
# Audit the complete member without admitting widened ARM7 wire records into
# the resident link. A guest32 WM boundary is required before admission.
set(native_wm_requests "${native_root}/lib/NitroSDK/src/wm_requests.c")
# The coordinated source list above already declares its single output.
add_library(heartgold_wm_requests_audit OBJECT EXCLUDE_FROM_ALL "${native_wm_requests}")
target_compile_definitions(heartgold_wm_requests_audit PRIVATE
    "$<TARGET_PROPERTY:heartgold_main,COMPILE_DEFINITIONS>")
target_include_directories(heartgold_wm_requests_audit PRIVATE
    "$<TARGET_PROPERTY:heartgold_main,INCLUDE_DIRECTORIES>")
target_compile_options(heartgold_wm_requests_audit PRIVATE
    "$<TARGET_PROPERTY:heartgold_main,COMPILE_OPTIONS>")
target_link_libraries(heartgold_wm_requests_audit PRIVATE nitro_config)
add_dependencies(heartgold_wm_requests_audit
    heartgold_overlay_native_sources heartgold_native_headers fx_constants)
hg_python_test(linker_contracts test_linker_contracts.py
    --root "${PROJECT_SOURCE_DIR}" --build "${PROJECT_BINARY_DIR}"
    --compiler "${CMAKE_C_COMPILER}")
target_link_libraries(heartgold_main PUBLIC heartgold_runtime)
target_sources(heartgold_main PRIVATE "${PROJECT_SOURCE_DIR}/hardware_drivers/g2d/resource_native.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/g2d/nanr_decode.c")
target_link_libraries(heartgold_main PRIVATE nitro_sdk)

# Original ARM9 overlay 60 (intro_title).
# Compile original sources separately; native loading is implemented later.
add_library(heartgold_intro_title STATIC ${hg_original_image_intro_title_sources})

# Reuse the original main-image compiler environment at generation time.
# Empty properties expand to empty lists rather than NOTFOUND paths.
target_compile_definitions(heartgold_intro_title PRIVATE
    "$<TARGET_PROPERTY:heartgold_main,COMPILE_DEFINITIONS>")
target_include_directories(heartgold_intro_title PRIVATE
    "$<TARGET_PROPERTY:heartgold_main,INCLUDE_DIRECTORIES>")
target_compile_options(heartgold_intro_title PRIVATE
    "$<TARGET_PROPERTY:heartgold_main,COMPILE_OPTIONS>")
target_link_libraries(heartgold_intro_title PRIVATE nitro_sdk)

add_dependencies(heartgold_intro_title
    heartgold_native_headers
    fx_constants
)

target_compile_options(heartgold_main PRIVATE "$<$<COMPILE_LANGUAGE:C,CXX>:-include${hg_native_overlay_header}>")

# HG_POKEMON_VFS_ABI
# Preserve original include ordering and redirect serialized ABI headers.
set(hg_pokemon_vfs "${PROJECT_BINARY_DIR}/native/pokemon-abi-vfs.json")

file(GENERATE OUTPUT "${hg_pokemon_vfs}" CONTENT
"{
  \"version\": 0,
  \"use-external-names\": false,
  \"roots\": [
    {
      \"type\": \"file\",
      \"name\": \"${game_source}/include/pokemon_types_def.h\",
      \"external-contents\": \"${native_root}/include/pokemon_types_def.h\"
    },
    {
      \"type\": \"file\",
      \"name\": \"${game_source}/include/mystery_gift.h\",
      \"external-contents\": \"${native_root}/include/mystery_gift.h\"
    }
  ]
}
")

target_compile_options(heartgold_main PRIVATE
    "$<$<COMPILE_LANGUAGE:C,CXX>:-ivfsoverlay${hg_pokemon_vfs}>"
)

# Match config.mk: GF_ASSERT expressions include required resource-registration
# calls, so compiling them out changes the original game behavior.
target_compile_definitions(heartgold_main PRIVATE HEARTGOLD ENGLISH PM_KEEP_ASSERTS
    HG_GAME_REVISION="${HEARTGOLD_COMMIT}" HG_USE_ORIGINAL_WM
    OS_IE_VBLANK=OS_IE_V_BLANK OS_IE_HBLANK=OS_IE_H_BLANK)
target_include_directories(heartgold_main PRIVATE
    "${PROJECT_SOURCE_DIR}/hardware_drivers"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/os"
    "${native_root}/include" "${native_root}/lib/include" "${native_root}/src"
    "${game_source}/src" "${game_source}/include" "${game_source}/include/library"
    "${game_source}/files" "${PROJECT_BINARY_DIR}/generated/files")
target_compile_options(heartgold_main PRIVATE
    "-idirafter${game_source}/lib/include"
    "-idirafter${game_source}/lib/NitroSDK/include")
add_dependencies(heartgold_main fx_constants heartgold_native_headers)
foreach(source src/field_transition_tasks.c src/wifi_plaza/wifi_plaza_player_info.c)
    set_property(SOURCE "${game_source}/${source}" APPEND PROPERTY COMPILE_OPTIONS
        -include "${native_root}/lib/NitroDWC/src/tree-iterator4.h")
endforeach()
set_property(SOURCE "${game_source}/src/colosseum.c" APPEND PROPERTY COMPILE_OPTIONS
    -include "${game_source}/lib/include/cw/function_target.h")

# assets.cmake
# Original host tools and asset recipes. All generated data stays in build/.
find_program(HG_ASSET_OBJCOPY NAMES llvm-objcopy)
find_program(HG_ASSET_READELF NAMES llvm-readelf)
if(NOT HG_ASSET_OBJCOPY OR NOT HG_ASSET_READELF)
    # Keg-only LLVM need not be on PATH. Query its installed prefix, never assume it.
    find_program(HOMEBREW_EXECUTABLE NAMES brew)
    if(HOMEBREW_EXECUTABLE)
        execute_process(COMMAND "${HOMEBREW_EXECUTABLE}" --prefix llvm
            OUTPUT_VARIABLE llvm_prefix OUTPUT_STRIP_TRAILING_WHITESPACE
            RESULT_VARIABLE failed ERROR_QUIET)
        if(NOT failed)
            find_program(HG_ASSET_OBJCOPY NAMES llvm-objcopy HINTS "${llvm_prefix}/bin")
            find_program(HG_ASSET_READELF NAMES llvm-readelf HINTS "${llvm_prefix}/bin")
        endif()
    endif()
    if(NOT HG_ASSET_OBJCOPY OR NOT HG_ASSET_READELF)
        message(FATAL_ERROR "Game assets require llvm-objcopy and llvm-readelf. Install LLVM and expose its bin directory through PATH or CMAKE_PROGRAM_PATH.")
    endif()
endif()
find_package(PNG REQUIRED)
find_package(ZLIB REQUIRED)
set(hg_tools "${game_source}/tools")

file(GLOB nitroarc_sources CONFIGURE_DEPENDS "${hg_tools}/nitroarc/src/*.c")
add_executable(hg_nitroarc "${hg_tools}/nitroarc/lib/nitroarc.c" ${nitroarc_sources})
target_include_directories(hg_nitroarc PRIVATE "${hg_tools}/nitroarc/lib/include")
set_target_properties(hg_nitroarc PROPERTIES OUTPUT_NAME nitroarc)
add_executable(hg_nitroarc_index "${PROJECT_SOURCE_DIR}/compiler/assets/tool.c"
    "${hg_tools}/nitroarc/src/common.c" "${hg_tools}/nitroarc/lib/nitroarc.c")
target_compile_definitions(hg_nitroarc_index PRIVATE HG_ASSET_NITROARC_INDEX)
target_include_directories(hg_nitroarc_index PRIVATE "${hg_tools}"
    "${hg_tools}/nitroarc/lib/include")
set_target_properties(hg_nitroarc_index PROPERTIES OUTPUT_NAME nitroarc-index)
add_library(hg_msgenc_core OBJECT
    "${hg_tools}/msgenc/Options.cpp" "${hg_tools}/msgenc/MessagesConverter.cpp"
    "${hg_tools}/msgenc/MessagesDecoder.cpp" "${hg_tools}/msgenc/MessagesEncoder.cpp"
    "${hg_tools}/msgenc/Gmm.cpp" "${hg_tools}/msgenc/pugixml.cpp")
target_compile_features(hg_msgenc_core PRIVATE cxx_std_17)
target_compile_options(hg_msgenc_core PRIVATE -O2)
target_compile_definitions(hg_msgenc_core PRIVATE NDEBUG)
add_executable(hg_msgenc "${hg_tools}/msgenc/msgenc.cpp" $<TARGET_OBJECTS:hg_msgenc_core>)
target_compile_features(hg_msgenc PRIVATE cxx_std_17)
target_compile_definitions(hg_msgenc PRIVATE NDEBUG)
set_target_properties(hg_msgenc PROPERTIES OUTPUT_NAME msgenc)
add_executable(hg_jsonproc "${hg_tools}/jsonproc/jsonproc.cpp")
target_compile_features(hg_jsonproc PRIVATE cxx_std_11)
target_include_directories(hg_jsonproc PRIVATE "${hg_tools}/jsonproc")
set_target_properties(hg_jsonproc PROPERTIES OUTPUT_NAME jsonproc)
set(gfx "${hg_tools}/nitrogfx")
add_library(hg_nitrogfx_core OBJECT
    "${gfx}/main.c" "${gfx}/convert_png.c" "${gfx}/gfx.c" "${gfx}/jasc_pal.c"
    "${gfx}/lz.c" "${gfx}/rl.c" "${gfx}/util.c" "${gfx}/font.c"
    "${gfx}/huff.c" "${gfx}/json.c" "${gfx}/cJSON.c")
target_compile_features(hg_nitrogfx_core PRIVATE c_std_17)
target_compile_definitions(hg_nitrogfx_core PRIVATE PNG_SKIP_SETJMP_CHECK main=hg_nitrogfx_entry)
target_compile_options(hg_nitrogfx_core PRIVATE -O2)
target_link_libraries(hg_nitrogfx_core PRIVATE PNG::PNG ZLIB::ZLIB)
add_executable(hg_nitrogfx "${PROJECT_SOURCE_DIR}/compiler/assets/tool.c" $<TARGET_OBJECTS:hg_nitrogfx_core>)
target_link_libraries(hg_nitrogfx PRIVATE PNG::PNG ZLIB::ZLIB)
set_target_properties(hg_nitrogfx PROPERTIES OUTPUT_NAME nitrogfx)
add_executable(hg_asset_compiler "${PROJECT_SOURCE_DIR}/compiler/assets/compiler.cpp"
    $<TARGET_OBJECTS:hg_nitrogfx_core>
    $<TARGET_OBJECTS:hg_msgenc_core>)
target_compile_features(hg_asset_compiler PRIVATE cxx_std_17)
target_compile_options(hg_asset_compiler PRIVATE -O2)
target_compile_definitions(hg_asset_compiler PRIVATE NDEBUG)
target_include_directories(hg_asset_compiler PRIVATE "${hg_tools}/jsonproc" "${hg_tools}/msgenc")
target_link_libraries(hg_asset_compiler PRIVATE PNG::PNG ZLIB::ZLIB)
# Bound recipe groups to 32 members; an edit rebuilds at most one group.
function(hg_asset_json_string result value)
    # Most manifest fields are ordinary paths/flags. Their bytes need no JSON
    # escaping, so avoid five string-copy operations per field.
    if("${value}" MATCHES "^[A-Za-z0-9_./:+ =@,()<>-]*$")
        set(${result} "\"${value}\"" PARENT_SCOPE)
        return()
    endif()

    string(REPLACE "\\" "\\\\" value "${value}")
    string(REPLACE "\"" "\\\"" value "${value}")
    string(REPLACE "\n" "\\n" value "${value}")
    string(REPLACE "\r" "\\r" value "${value}")
    string(REPLACE "\t" "\\t" value "${value}")
    set(${result} "\"${value}\"" PARENT_SCOPE)
endfunction()

function(hg_asset_batches target kind work output_dir sources)
    set(common)
    foreach(argument IN LISTS ARGN)
        hg_asset_json_string(quoted "${argument}")
        list(APPEND common "${quoted}")
    endforeach()
    list(JOIN common "," common)
    hg_asset_json_string(work_json "${work}")
    hg_asset_json_string(output_json "${output_dir}")
    list(LENGTH sources total)
    set(index 0)
    set(batch 0)
    set(inputs)
    set(outputs)
    set(byproducts)
    set(source_json)
    foreach(source IN LISTS sources)
        get_filename_component(stem "${source}" NAME_WE)
        list(APPEND inputs "${source}")
        list(APPEND outputs "${output_dir}/${stem}.bin")
        list(APPEND byproducts "${work}/${stem}.o" "${work}/${stem}.d")
        if(kind STREQUAL "zone")
            list(APPEND byproducts "${work}/${stem}.s")
        endif()
        hg_asset_json_string(quoted "${source}")
        list(APPEND source_json "${quoted}")
        math(EXPR index "${index}+1")
        list(LENGTH inputs count)
        if(count EQUAL 32 OR index EQUAL total)
            set(manifest "${work}/batch-${batch}.json")
            set(batch_dep "${work}/batch-${batch}.d")
            list(JOIN source_json "," source_json)
            file(GENERATE OUTPUT "${manifest}" CONTENT
                "{\"kind\":\"${kind}\",\"work\":${work_json},\"output\":${output_json},\"common\":[${common}],\"sources\":[${source_json}]}\n")
            add_custom_command(OUTPUT ${outputs}
                BYPRODUCTS ${byproducts} "${batch_dep}"
                COMMAND "${Python3_EXECUTABLE}" -B "${hg_cmake_dir}/assets/asset_manifest.py" --task build_asset_batch
                    --manifest "${manifest}" --depfile "${batch_dep}"
                DEPENDS ${inputs} "${manifest}" ${hg_asset_batch_dependencies}
                    "${hg_cmake_dir}/assets/asset_manifest.py"
                    "${hg_cmake_dir}/assets/asset_manifest.py"
                    "${hg_cmake_dir}/assets/asset_manifest.py"
                DEPFILE "${batch_dep}"
                COMMENT "Generating ${target}: batch ${batch} (${count} original recipes)"
                VERBATIM)
            math(EXPR batch "${batch}+1")
            set(inputs)
            set(outputs)
            set(byproducts)
            set(source_json)
        endif()
    endforeach()
endfunction()

# native_assets.cmake
# Source-owned asset plans. Every output has one producer; no per-member shells.
function(hg_asset_array output)
    set(items)
    foreach(value IN LISTS ARGN)
        hg_asset_json_string(quoted "${value}")
        list(APPEND items "${quoted}")
    endforeach()
    list(JOIN items "," items)
    set(${output} "[${items}]" PARENT_SCOPE)
endfunction()

function(hg_asset_host_job group kind inputs outputs)
    hg_asset_array(input_json ${inputs})
    hg_asset_array(output_json ${outputs})
    hg_asset_array(arguments ${ARGN})
    set(job "{\"kind\":\"${kind}\",\"inputs\":${input_json},\"outputs\":${output_json},\"args\":${arguments}}")
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_${group}_JOBS "${job}")
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_${group}_OUTPUTS ${outputs})
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_${group}_INPUTS ${inputs})
    set_source_files_properties(${outputs} PROPERTIES GENERATED TRUE)
endfunction()

function(hg_asset_gfx input output)
    set(inputs "${input}")
    if(EXISTS "${input}.key")
        list(APPEND inputs "${input}.key")
    endif()
    hg_asset_host_job(graphics gfx "${inputs}" "${output}" nitrogfx "${input}" "${output}" ${ARGN})
endfunction()

function(hg_native_asset_data target kind work output_dir sources)
    foreach(source IN LISTS sources)
        get_filename_component(stem "${source}" NAME_WE)
        file(RELATIVE_PATH relative "${game_source}" "${source}")
        set(output "${output_dir}/${stem}.bin")
        hg_asset_json_string(source_json "${relative}")
        hg_asset_json_string(output_json "${output}")
        set_property(GLOBAL APPEND PROPERTY HG_ASSET_data_JOBS "{\"source\":${source_json},\"output\":${output_json}}")
        set_property(GLOBAL APPEND PROPERTY HG_ASSET_data_OUTPUTS "${output}")
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_data_INPUTS "${source}")
        set_source_files_properties("${output}" PROPERTIES GENERATED TRUE)
    endforeach()
endfunction()

function(hg_native_assets_finalize)
    foreach(group messages graphics data)
        get_property(jobs GLOBAL PROPERTY HG_ASSET_${group}_JOBS)
        get_property(outputs GLOBAL PROPERTY HG_ASSET_${group}_OUTPUTS)
        get_property(inputs GLOBAL PROPERTY HG_ASSET_${group}_INPUTS)
        list(REMOVE_DUPLICATES outputs)
        list(REMOVE_DUPLICATES inputs)
        # Internal outputs are scheduled by the batch compiler itself.
        # Ninja tracks only dependencies external to this batch.
        set(external_inputs ${inputs})
        list(REMOVE_ITEM external_inputs ${outputs})
        list(JOIN jobs ",\n" jobs)
        set(raw "${PROJECT_BINARY_DIR}/asset-plans/${group}.source.json")
        file(CONFIGURE OUTPUT "${raw}" CONTENT "{\"mode\":\"${group}\",\"jobs\":[${jobs}]}\n" @ONLY)
        if(NOT group STREQUAL "data")
            execute_process(COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/compiler/guest32/closure.py" --task plan
                --plan "${raw}" --prepare COMMAND_ERROR_IS_FATAL ANY)
            file(READ "${PROJECT_BINARY_DIR}/asset-plans/${group}.source.ordered.json" ordered)
            string(JSON jobs GET "${ordered}" jobs)
        else()
            set(jobs "[${jobs}]")
        endif()
        set(plan "${PROJECT_BINARY_DIR}/asset-plans/${group}.json")
        set(receipt "${PROJECT_BINARY_DIR}/asset-plans/${group}-receipt.json")
        set(report "${PROJECT_BINARY_DIR}/asset-plans/${group}-profile.json")
        set(mode "host")
        if(group STREQUAL "data")
            set(mode "data")
        endif()
        file(GENERATE OUTPUT "${plan}" CONTENT
            "{\"mode\":\"${mode}\",\"binary\":\"${PROJECT_BINARY_DIR}\",\"game\":\"${game_source}\",\"ntr\":\"${ntr_source}\",\"generated\":\"${PROJECT_BINARY_DIR}/generated/files\",\"catalogue\":\"${PROJECT_SOURCE_DIR}/compiler/assets/constants.json.gz\",\"receipt\":\"${receipt}\",\"workers\":4,\"common\":[\"$<TARGET_FILE:PNG::PNG>\",\"$<TARGET_FILE:ZLIB::ZLIB>\"],\"jobs\":${jobs}}\n")
        add_custom_command(
            OUTPUT ${outputs}
            COMMAND $<TARGET_FILE:hg_asset_compiler> "${plan}" "${report}"
            DEPENDS hg_asset_compiler
                $<TARGET_FILE:hg_asset_compiler>
                "${plan}"
                "${PROJECT_SOURCE_DIR}/compiler/assets/constants.json.gz"
                ${external_inputs}
            WORKING_DIRECTORY "${PROJECT_BINARY_DIR}"
            COMMENT "Generating declared ${group} assets"
            VERBATIM)
        add_custom_target(heartgold_asset_${group} DEPENDS ${outputs})
    endforeach()
    add_dependencies(heartgold_asset_messages hg_asset_trainer_gmm)
    add_dependencies(heartgold_msg_assets heartgold_asset_messages)
    add_dependencies(heartgold_asset_data heartgold_msg_assets)
    foreach(target heartgold_scr_seq_assets heartgold_move_script_assets heartgold_subscript_assets heartgold_zone_event_assets)
        add_dependencies(${target} heartgold_asset_data)
    endforeach()
    get_property(archives GLOBAL PROPERTY HG_ASSET_ARCHIVE_TARGETS)
    foreach(target IN LISTS archives)
        if(NOT target MATCHES "heartgold_(scr_seq|move_script|subscript|zone_event)_assets")
            add_dependencies(${target} heartgold_asset_graphics heartgold_asset_data)
        endif()
    endforeach()
    add_dependencies(heartgold_sound_archive_assets heartgold_asset_graphics)
endfunction()
cmake_language(DEFER CALL hg_native_assets_finalize)

function(hg_native_asset_record source output)
    file(RELATIVE_PATH relative "${game_source}" "${source}")
    hg_asset_json_string(source_json "${relative}")
    hg_asset_json_string(output_json "${output}")
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_data_JOBS "{\"source\":${source_json},\"output\":${output_json}}")
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_data_OUTPUTS "${output}")
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_data_INPUTS "${source}")
    set_source_files_properties("${output}" PROPERTIES GENERATED TRUE)
endfunction()


set(elf_reader "${PROJECT_BINARY_DIR}/native-tools/o2narc/RelocElfReader.cpp")
native_generate(o2narc-reader "${hg_tools}/o2narc/RelocElfReader.cpp" "${elf_reader}")
add_executable(hg_o2narc
    "${hg_tools}/o2narc/o2narc.cpp" "${hg_tools}/o2narc/Options.cpp" "${elf_reader}")
target_compile_features(hg_o2narc PRIVATE cxx_std_17)
target_include_directories(hg_o2narc PRIVATE "${hg_tools}/o2narc")
set_target_properties(hg_o2narc PROPERTIES OUTPUT_NAME o2narc)

# A NARC always has explicit member inputs and original ordering/exclusions.
function(hg_narc target relative directory)
    if(NOT ARGN)
        message(FATAL_ERROR "Empty original archive recipe: ${relative}")
    endif()
    set(original "${game_source}/files/${relative}")
    set(metadata)
    foreach(name .narcorder .narcignore)
        if(EXISTS "${original}/${name}")
            if(NOT "${directory}" STREQUAL "${original}")
                configure_file("${original}/${name}" "${directory}/${name}" COPYONLY)
            endif()
            list(APPEND metadata "${directory}/${name}")
        endif()
    endforeach()
    set(archive "${PROJECT_BINARY_DIR}/generated/files/${relative}.narc")
    set(index "${PROJECT_BINARY_DIR}/generated/files/${relative}.naix")
    get_filename_component(parent "${archive}" DIRECTORY)
    add_custom_command(OUTPUT "${archive}" "${index}"
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${parent}"
        COMMAND $<TARGET_FILE:hg_nitroarc> -cf "${archive}" --index-namespace "${directory}"
        DEPENDS hg_nitroarc ${ARGN} ${metadata}
        VERBATIM)
    add_custom_target(${target} DEPENDS "${archive}" "${index}")
    set_property(GLOBAL APPEND PROPERTY HG_ASSET_ARCHIVE_TARGETS "${target}")
endfunction()

# Script/event indices depend on original member names, not payload bytes.
# Both phases use one declared order and Nintendo's existing tool algorithms.
function(hg_ordered_archive target relative directory)
    if(NOT ARGN)
        message(FATAL_ERROR "Empty original archive recipe: ${relative}")
    endif()
    set(order "${PROJECT_BINARY_DIR}/generated/${target}-order.txt")
    set(contents "")
    foreach(member IN LISTS ARGN)
        get_filename_component(name "${member}" NAME)
        string(APPEND contents "${name}\n")
    endforeach()
    file(GENERATE OUTPUT "${order}" CONTENT "${contents}")
    set(archive "${PROJECT_BINARY_DIR}/generated/files/${relative}.narc")
    set(index "${PROJECT_BINARY_DIR}/generated/files/${relative}.naix")
    get_filename_component(parent "${archive}" DIRECTORY)
    add_custom_command(OUTPUT "${index}"
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${parent}"
        COMMAND $<TARGET_FILE:hg_nitroarc_index> "${archive}" "${order}"
        DEPENDS hg_nitroarc_index "${order}" VERBATIM)
    add_custom_target(${target}_index DEPENDS "${index}")
    add_custom_command(OUTPUT "${archive}"
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${parent}"
        COMMAND $<TARGET_FILE:hg_nitroarc> -cf "${archive}" -T "${order}" -E "*" "${directory}"
        DEPENDS hg_nitroarc "${order}" ${ARGN} VERBATIM)
    add_custom_target(${target} DEPENDS "${archive}")
    add_dependencies(${target} ${target}_index)
endfunction()

set(matrix "${game_source}/files/fielddata/mapmatrix/map_matrix")
file(GLOB matrix_members CONFIGURE_DEPENDS "${matrix}/map_matrix_*.bin")
hg_narc(heartgold_mapmatrix_assets "fielddata/mapmatrix/map_matrix" "${matrix}" ${matrix_members})
# heartgold_messages.cmake
# Original message encoding rules from pinned pokeheartgold/msg.mk.
set(hg_msg_source "${game_source}/files/msgdata/msg")
set(hg_msg_dir "${PROJECT_BINARY_DIR}/generated/files/msgdata/msg")
set(hg_msg_mk "${game_source}/files/msgdata/msg.mk")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${hg_msg_mk}")

file(GLOB hg_gmms CONFIGURE_DEPENDS "${hg_msg_source}/*.gmm")

set(hg_trainer_gmm "${hg_msg_dir}/msg_0729.gmm")
add_custom_command(
    OUTPUT "${hg_trainer_gmm}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${hg_msg_dir}"
    COMMAND $<TARGET_FILE:hg_jsonproc>
        "${game_source}/files/poketool/trainer/trainers.json"
        "${game_source}/files/poketool/trainer/trname.json.txt"
        "${hg_trainer_gmm}"
    COMMAND "${Python3_EXECUTABLE}" -B "${hg_cmake_dir}/assets/asset_manifest.py"
        --task escape_gmm --input "${hg_trainer_gmm}"
    DEPENDS hg_jsonproc
        "${game_source}/files/poketool/trainer/trainers.json"
        "${game_source}/files/poketool/trainer/trname.json.txt"
        "${hg_cmake_dir}/assets/asset_manifest.py"
    VERBATIM)

add_custom_target(hg_asset_trainer_gmm DEPENDS "${hg_trainer_gmm}")

list(APPEND hg_gmms "${hg_trainer_gmm}")

# Sort by message filename, not absolute source path.
# The generated trainer message must occupy its original archive index.
set(hg_named_gmms)
foreach(gmm IN LISTS hg_gmms)
    get_filename_component(name "${gmm}" NAME)
    list(APPEND hg_named_gmms "${name}|${gmm}")
endforeach()
list(SORT hg_named_gmms)

set(hg_gmms)
foreach(entry IN LISTS hg_named_gmms)
    string(REGEX REPLACE "^[^|]*\\|" "" gmm "${entry}")
    list(APPEND hg_gmms "${gmm}")
endforeach()
file(READ "${hg_msg_mk}" hg_msg_rules)

set(hg_bins)
set(hg_archive_order "")
foreach(gmm IN LISTS hg_gmms)
    get_filename_component(stem "${gmm}" NAME_WE)
    set(bin "${hg_msg_dir}/${stem}.bin")
    set(header "${hg_msg_dir}/${stem}.h")

    string(REGEX MATCH
        "files/msgdata/msg/${stem}\\.bin: MSGENCFLAGS \\+= -k (0x[0-9A-Fa-f]+)"
        found "${hg_msg_rules}")

    set(key_args)
    if(found)
        list(APPEND key_args -k "${CMAKE_MATCH_1}")
    endif()

    hg_asset_host_job(messages message "${gmm};${game_source}/charmap.txt;${hg_msg_mk}" "${bin};${header}"
        msgenc -e -c "${game_source}/charmap.txt" --gmm
        -H "generated/files/msgdata/msg/${stem}.h" ${key_args} "${gmm}" "${bin}")

    list(APPEND hg_bins "${bin}")
    string(APPEND hg_archive_order "${stem}.bin\n")
endforeach()

set(hg_order "${PROJECT_BINARY_DIR}/generated/message-order.txt")
file(GENERATE OUTPUT "${hg_order}" CONTENT "${hg_archive_order}")

set(hg_narc "${PROJECT_BINARY_DIR}/generated/files/msgdata/msg.narc")
set(hg_naix "${PROJECT_BINARY_DIR}/generated/files/msgdata/msg.naix")

add_custom_command(
    OUTPUT "${hg_narc}" "${hg_naix}"
    COMMAND $<TARGET_FILE:hg_nitroarc>
        -cf "${hg_narc}" --index-namespace
        -T "${hg_order}" -E "*"
        "${hg_msg_dir}"
    DEPENDS hg_nitroarc ${hg_bins} "${hg_order}"
    VERBATIM)

add_custom_target(heartgold_msg_assets DEPENDS "${hg_narc}" "${hg_naix}")

list(LENGTH hg_gmms hg_count)
message(STATUS "HeartGold: Dialogue & interface - ${hg_count} text banks configured (NPC conversations, battle messages, menus, Pokedex and item descriptions)")

# graphics.cmake
# --- otherpoke ---
# Build the original HeartGold otherpoke archive from its conversion manifest.
set(hg_other_source "${game_source}/files/poketool/pokegra")
set(hg_other_manifest "${hg_other_source}/otherpoke.txt")
set(hg_other_build
    "${PROJECT_BINARY_DIR}/generated/files/poketool/pokegra/build-otherpoke")

set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${hg_other_manifest}")

file(STRINGS "${hg_other_manifest}" hg_other_lines)

set(hg_other_outputs)
foreach(instruction IN LISTS hg_other_lines)
    string(STRIP "${instruction}" instruction)
    if(instruction STREQUAL "" OR instruction MATCHES "^#")
        continue()
    endif()

    separate_arguments(parts UNIX_COMMAND "${instruction}")
    list(LENGTH parts count)
    if(count LESS 3)
        message(FATAL_ERROR "Invalid otherpoke instruction: ${instruction}")
    endif()

    list(GET parts 0 relative_input)
    list(GET parts 1 relative_output)
    list(REMOVE_AT parts 0 1)

    set(input "${game_source}/${relative_input}")
    set(output "${relative_output}")
    set(expected_prefix "files/poketool/pokegra/build-otherpoke/")

    string(FIND "${relative_output}" "${expected_prefix}" prefix_pos)
    if(NOT prefix_pos EQUAL 0)
        message(FATAL_ERROR "Unexpected otherpoke output: ${relative_output}")
    endif()

    string(REPLACE "${expected_prefix}" "${hg_other_build}/"
        output "${relative_output}")

    if(NOT EXISTS "${input}")
        message(FATAL_ERROR "Missing original sprite: ${input}")
    endif()

    set(inputs "${input}" "${hg_other_manifest}")
    if(EXISTS "${input}.key")
        list(APPEND inputs "${input}.key")
    endif()

    hg_asset_gfx("${input}" "${output}" ${parts})

    list(APPEND hg_other_outputs "${output}")
endforeach()

list(LENGTH hg_other_outputs hg_other_count)
if(NOT hg_other_count EQUAL 261)
    message(FATAL_ERROR
        "Expected 261 original otherpoke conversions, found ${hg_other_count}")
endif()

hg_narc(heartgold_otherpoke_assets "poketool/pokegra/otherpoke"
    "${hg_other_build}" ${hg_other_outputs})

# --- graphics ---
# Original Nitro graphics conversions. Each specification is input|output|flags.
function(hg_graphics_archive target relative_archive)
    set(source "${game_source}/files/${relative_archive}")
    set(output "${PROJECT_BINARY_DIR}/generated/files/${relative_archive}")
    set(members)
    foreach(spec IN LISTS ARGN)
        string(REPLACE "|" ";" fields "${spec}")
        list(LENGTH fields count)
        if(NOT count EQUAL 3)
            message(FATAL_ERROR "Invalid original graphics conversion: ${spec}")
        endif()
        list(GET fields 0 input_name)
        list(GET fields 1 output_name)
        list(GET fields 2 options)
        separate_arguments(flags UNIX_COMMAND "${options}")
        set(input "${source}/${input_name}")
        if(NOT EXISTS "${input}")
            message(FATAL_ERROR "Missing original graphics source: ${input}")
        endif()
        set(inputs "${input}")
        if(EXISTS "${input}.key")
            list(APPEND inputs "${input}.key")
        endif()
        set(member "${output}/${output_name}")
        hg_asset_gfx("${input}" "${member}" ${flags})
        list(APPEND members "${member}")
    endforeach()
    hg_narc(${target} "${relative_archive}" "${output}" ${members})
endfunction()

# Original files/data/sbox_gra.mk and graphics_files_rules.mk.
hg_graphics_archive(heartgold_sbox_assets "data/sbox_gra"
    "sbox_gra.png|sbox_gra.NCLR|-bitdepth 4 -nopad -pcmp"
    "sbox_gra.png|sbox_gra.NCGR|-version101 -sopc")
hg_graphics_archive(heartgold_camera_assets "graphic/camera_viewfinder"
    "camera_viewfinder.png|camera_viewfinder.NCLR|"
    "camera_viewfinder.png|camera_viewfinder.NCGR.lz|-version101 -sopc"
    "camera_viewfinder.NSCR|camera_viewfinder.NSCR.lz|")

# Original preview_graphic recipes: paired PNG palettes/characters and NSCR data.
set(hg_preview_source "${game_source}/files/fielddata/graphic/preview_graphic/preview_graphic")
foreach(metadata .narcorder .narcignore)
    if(NOT EXISTS "${hg_preview_source}/${metadata}")
        message(FATAL_ERROR "Missing original preview metadata: ${metadata}")
    endif()
endforeach()
file(GLOB hg_preview_pngs CONFIGURE_DEPENDS "${hg_preview_source}/*.png")
file(GLOB hg_preview_screens CONFIGURE_DEPENDS "${hg_preview_source}/*.NSCR")
list(LENGTH hg_preview_pngs hg_preview_png_count)
list(LENGTH hg_preview_screens hg_preview_screen_count)
if(hg_preview_png_count EQUAL 0 OR NOT hg_preview_png_count EQUAL hg_preview_screen_count)
    message(FATAL_ERROR "Unexpected original map preview asset counts")
endif()
set(hg_preview_conversions)
foreach(png IN LISTS hg_preview_pngs)
    get_filename_component(stem "${png}" NAME_WE)
    list(APPEND hg_preview_conversions
        "${stem}.png|${stem}.NCLR|-bitdepth 8 -nopad"
        "${stem}.png|${stem}.NCGR.lz|-bitdepth 8 -version101 -sopc")
endforeach()
foreach(screen IN LISTS hg_preview_screens)
    get_filename_component(name "${screen}" NAME)
    list(APPEND hg_preview_conversions "${name}|${name}.lz|")
endforeach()
hg_graphics_archive(heartgold_preview_assets
    "fielddata/graphic/preview_graphic/preview_graphic" ${hg_preview_conversions})

# These archives already contain original Nintendo binary graphics. Packing their
# read-only directories directly avoids a second copied resource tree.
set(hg_graphics_root "${game_source}/files")
file(GLOB hg_record_members CONFIGURE_DEPENDS
    "${hg_graphics_root}/application/record/record/*.bin"
    "${hg_graphics_root}/application/record/record/*.NCLR")
hg_narc(heartgold_record_assets "application/record/record"
    "${hg_graphics_root}/application/record/record" ${hg_record_members})
file(GLOB hg_plist_members CONFIGURE_DEPENDS
    "${hg_graphics_root}/graphic/plist_gra/*.NANR"
    "${hg_graphics_root}/graphic/plist_gra/*.NCER"
    "${hg_graphics_root}/graphic/plist_gra/*.NCGR"
    "${hg_graphics_root}/graphic/plist_gra/*.NCLR"
    "${hg_graphics_root}/graphic/plist_gra/*.NSCR")
hg_narc(heartgold_plist_assets "graphic/plist_gra"
    "${hg_graphics_root}/graphic/plist_gra" ${hg_plist_members})
file(GLOB hg_item_icon_members CONFIGURE_DEPENDS
    "${hg_graphics_root}/itemtool/itemdata/item_icon/*.NANR"
    "${hg_graphics_root}/itemtool/itemdata/item_icon/*.NCLR"
    "${hg_graphics_root}/itemtool/itemdata/item_icon/*.NCGR"
    "${hg_graphics_root}/itemtool/itemdata/item_icon/*.NCER")
hg_narc(heartgold_item_icon_assets "itemtool/itemdata/item_icon"
    "${hg_graphics_root}/itemtool/itemdata/item_icon" ${hg_item_icon_members})

# Original Name Entry assets: palettes are copied, other binary graphics compressed.
set(hg_namein_source "${hg_graphics_root}/data/namein")
set(hg_namein_output "${PROJECT_BINARY_DIR}/generated/files/data/namein")
file(GLOB hg_namein_sources CONFIGURE_DEPENDS "${hg_namein_source}/namein_*")
list(LENGTH hg_namein_sources hg_namein_count)
if(NOT hg_namein_count EQUAL 19)
    message(FATAL_ERROR "Expected 19 original namein assets, found ${hg_namein_count}")
endif()
set(hg_namein_members)
foreach(input IN LISTS hg_namein_sources)
    get_filename_component(name "${input}" NAME)
    if(name MATCHES "\\.NCLR$")
        set(output "${hg_namein_output}/${name}")
        hg_asset_host_job(graphics copy "${input}" "${output}")
    else()
        set(output "${hg_namein_output}/${name}.lz")
        hg_asset_gfx("${input}" "${output}")
    endif()
    list(APPEND hg_namein_members "${output}")
endforeach()
hg_narc(heartgold_namein_assets "data/namein" "${hg_namein_output}" ${hg_namein_members})

# --- ppark ---
# Original Pal Park JSON and C records; no runtime header overrides or copies.
set(hg_ppark_source "${game_source}/files/arc")
set(hg_ppark_work "${PROJECT_BINARY_DIR}/generated/ppark")
set(hg_ppark_members "${PROJECT_BINARY_DIR}/generated/files/arc/ppark")
set(hg_ppark_types "${hg_ppark_work}/ppark_data.h")
native_generate(ppark-types "${game_source}/include/catching_show.h" "${hg_ppark_types}")
set(hg_ppark_c "${hg_ppark_work}/ppark.c")
set(hg_ppark_obj "${hg_ppark_work}/ppark.o")
set(hg_ppark_bin "${hg_ppark_members}/000.bin")
set(hg_ppark_dep "${hg_ppark_work}/ppark.d")
hg_native_asset_record("${hg_ppark_source}/ppark.json" "${hg_ppark_bin}")
hg_narc(heartgold_ppark_assets "arc/ppark" "${hg_ppark_members}" "${hg_ppark_bin}")


# scripts.cmake
# --- zone event ---
# Original HeartGold zone-event archive, compiled for DS data layout.

set(hg_zone_source
    "${game_source}/files/fielddata/eventdata/zone_event")
set(hg_zone_template
    "${game_source}/files/fielddata/eventdata/zone_event.json.txt")
set(hg_zone_build
    "${PROJECT_BINARY_DIR}/generated/zone_event")

file(GLOB hg_zone_jsons CONFIGURE_DEPENDS
    "${hg_zone_source}/*.json")
list(SORT hg_zone_jsons)

list(LENGTH hg_zone_jsons hg_zone_count)

# Original archive member numbers must be contiguous.
set(hg_zone_expected_id 0)

foreach(json IN LISTS hg_zone_jsons)
    get_filename_component(stem "${json}" NAME_WE)

    if(NOT stem MATCHES "^[0-9][0-9][0-9]_")
        message(FATAL_ERROR "Invalid zone-event filename: ${stem}")
    endif()

    string(SUBSTRING "${stem}" 0 3 member_id)
    string(REGEX REPLACE "^0+" "" member_id "${member_id}")

    if(member_id STREQUAL "")
        set(member_id 0)
    endif()

    if(NOT member_id EQUAL hg_zone_expected_id)
        message(FATAL_ERROR
            "Zone-event archive member mismatch at ${stem}; "
            "expected ${hg_zone_expected_id}")
    endif()

    math(EXPR hg_zone_expected_id "${hg_zone_expected_id} + 1")
endforeach()

set(hg_zone_binaries)

set(hg_asset_batch_dependencies hg_jsonproc "${hg_zone_template}")
hg_native_asset_data("Map interactions" zone "${hg_zone_build}" "${hg_zone_build}" "${hg_zone_jsons}"
    --template "${hg_zone_template}" --jsonproc "$<TARGET_FILE:hg_jsonproc>"
    --clang "${CMAKE_C_COMPILER}" --objcopy "${HG_ASSET_OBJCOPY}" --readelf "${HG_ASSET_READELF}"
    --game "${game_source}" --libntr "${ntr_source}")
foreach(json IN LISTS hg_zone_jsons)
    get_filename_component(stem "${json}" NAME_WE)
    list(APPEND hg_zone_binaries "${hg_zone_build}/${stem}.bin")
endforeach()

hg_ordered_archive(heartgold_zone_event_assets "fielddata/eventdata/zone_event"
    "${hg_zone_build}" ${hg_zone_binaries})

message(STATUS
    "HeartGold: Map interactions - ${hg_zone_count} map-event layouts configured (NPC/object placement, door and stair warps, signs and coordinate triggers)")

# --- scripts ---
# Original field and battle script bytecode, using one assembler pipeline.
foreach(hg_script_archive fielddata/script/scr_seq battledata/script/move_script battledata/script/subscript)
get_filename_component(hg_script_name "${hg_script_archive}" NAME)
if(hg_script_name STREQUAL "scr_seq")
    set(hg_script_label "World & story")
    set(hg_script_description "NPC interactions, cutscenes, map events and story progression")
elseif(hg_script_name STREQUAL "move_script")
    set(hg_script_label "Pokemon battle moves")
    set(hg_script_description "attack execution, damage and move-specific effects")
elseif(hg_script_name STREQUAL "subscript")
    set(hg_script_label "Shared battle mechanics")
    set(hg_script_description "status conditions, abilities, held items, healing and battle messages")
endif()

set(hg_script_source
    "${game_source}/files/${hg_script_archive}")
set(hg_script_stage
    "${PROJECT_BINARY_DIR}/generated/${hg_script_name}_archive")
set(hg_script_work
    "${PROJECT_BINARY_DIR}/generated/${hg_script_name}_work")

file(GLOB hg_script_sources CONFIGURE_DEPENDS
    "${hg_script_source}/*.s")
list(SORT hg_script_sources)

list(LENGTH hg_script_sources hg_script_count)
set(expected_script_id 0)

foreach(source IN LISTS hg_script_sources)
    get_filename_component(stem "${source}" NAME_WE)

    if(NOT stem MATCHES "^${hg_script_name}_([0-9][0-9][0-9][0-9])(_[A-Za-z0-9_]+)?$")
        message(FATAL_ERROR "Unexpected script source: ${stem}")
    endif()

    string(REGEX REPLACE "^0+" "" id "${CMAKE_MATCH_1}")
    if(id STREQUAL "")
        set(id 0)
    endif()

    if(NOT id EQUAL expected_script_id)
        message(FATAL_ERROR
            "Script ID mismatch: expected ${expected_script_id}, "
            "found ${stem}. Verify the original NARC member order.")
    endif()

    math(EXPR expected_script_id "${expected_script_id} + 1")
endforeach()

set(hg_script_bins)

set(hg_asset_batch_dependencies)
hg_native_asset_data("${hg_script_label}" script "${hg_script_work}" "${hg_script_stage}" "${hg_script_sources}"
    --game "${game_source}" --libntr "${ntr_source}"
    --generated-files "${PROJECT_BINARY_DIR}/generated/files"
    --clang "${CMAKE_C_COMPILER}" --objcopy "${HG_ASSET_OBJCOPY}" --readelf "${HG_ASSET_READELF}")
foreach(source IN LISTS hg_script_sources)
    get_filename_component(stem "${source}" NAME_WE)
    list(APPEND hg_script_bins "${hg_script_stage}/${stem}.bin")
endforeach()

hg_ordered_archive(heartgold_${hg_script_name}_assets "${hg_script_archive}"
    "${hg_script_stage}" ${hg_script_bins})

add_dependencies(heartgold_${hg_script_name}_assets heartgold_msg_assets)

message(STATUS
    "HeartGold: ${hg_script_label} - ${hg_script_count} scripts configured (${hg_script_description})")

endforeach()
add_custom_target(heartgold_script_assets DEPENDS heartgold_scr_seq_assets heartgold_move_script_assets heartgold_subscript_assets)


# records.cmake
# --- encounters ---
# Original JSONPROC data, native layout-checked emission, original Nitroarc.

set(hg_encounter_source "${game_source}/files/fielddata/encountdata")
set(hg_encounter_json "${hg_encounter_source}/gs_enc_data.json")
set(hg_encounter_template "${hg_encounter_source}/gs_enc_data.json.txt")
set(hg_encounter_build "${PROJECT_BINARY_DIR}/generated/encountdata")
set(hg_encounter_archive_dir "${PROJECT_BINARY_DIR}/generated/files/fielddata/encountdata")
set(hg_encounter_c "${hg_encounter_build}/gs_enc_data.c")
set(hg_encounter_emitter "${PROJECT_SOURCE_DIR}/compiler/assets/tool.c")
set(hg_encounter_validator "${hg_cmake_dir}/assets/asset_manifest.py")

add_custom_command(
    OUTPUT "${hg_encounter_c}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${hg_encounter_build}"
    COMMAND $<TARGET_FILE:hg_jsonproc>
        "${hg_encounter_json}" "${hg_encounter_template}" "${hg_encounter_c}"
    DEPENDS hg_jsonproc "${hg_encounter_json}" "${hg_encounter_template}"
    VERBATIM)

add_custom_target(hg_encounter_data DEPENDS "${hg_encounter_c}")

set(hg_encounter_archives)
foreach(version IN ITEMS g s)
    if(version STREQUAL "g")
        set(variant ENC_HEARTGOLD)
    else()
        set(variant ENC_SOULSILVER)
    endif()

    set(emitter hg_encounters_${version})
    set(stage "${hg_encounter_build}/${version}")
    add_executable(${emitter} "${hg_encounter_emitter}")
    add_dependencies(${emitter} hg_encounter_data)
    target_link_libraries(${emitter} PRIVATE nitro_config)
    target_compile_definitions(${emitter} PRIVATE SDK_DATA_ONLY HG_ASSET_ENCOUNTERS ${variant})
    target_include_directories(${emitter} PRIVATE "${game_source}/include" "${hg_encounter_build}")
    set(narc "${hg_encounter_archive_dir}/${version}_enc_data.narc")
    set(naix "${hg_encounter_archive_dir}/${version}_enc_data.naix")

    add_custom_command(
        OUTPUT "${narc}" "${naix}"

        COMMAND "${CMAKE_COMMAND}" -E make_directory "${hg_encounter_archive_dir}"
        COMMAND "${CMAKE_COMMAND}" -E rm -rf "${stage}"
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${stage}"
        COMMAND $<TARGET_FILE:${emitter}> "${stage}" "${version}_enc_data"
        COMMAND $<TARGET_FILE:hg_nitroarc> -cf "${narc}" --index-namespace "${stage}"
        COMMAND "${Python3_EXECUTABLE}" "${hg_encounter_validator}" --task validate_heartgold_encounters
            --json "${hg_encounter_json}"
            --species "${game_source}/include/constants/species.h"
            --encounter-header "${game_source}/include/encounter_tables_narc.h"
            --map-headers "${game_source}/src/data/map_headers.h"
            --variant "${variant}"
            --narc "${narc}" --naix "${naix}"
        DEPENDS
            ${emitter} hg_nitroarc "${hg_encounter_c}"
            "${hg_encounter_emitter}" "${hg_encounter_validator}"
            "${game_source}/include/wild_encounter.h"
            "${game_source}/include/constants/species.h"
            "${game_source}/include/constants/maps.h"
            "${game_source}/include/encounter_tables_narc.h"
            "${game_source}/src/data/map_headers.h"
        VERBATIM)
    list(APPEND hg_encounter_archives "${narc}" "${naix}")
endforeach()

add_custom_target(heartgold_encounter_assets ALL DEPENDS ${hg_encounter_archives})

# CTest invokes the validator again even when the archive hasn't rebuilt.
# (Building the archive target is a prerequisite to running this test.)
foreach(version IN ITEMS g s)
    if(version STREQUAL "g")
        set(variant ENC_HEARTGOLD)
    else()
        set(variant ENC_SOULSILVER)
    endif()
    add_test(NAME "encounters_${version}" COMMAND "${Python3_EXECUTABLE}"
        "${hg_encounter_validator}" --task validate_heartgold_encounters
        --json "${hg_encounter_json}"
        --species "${game_source}/include/constants/species.h"
        --encounter-header "${game_source}/include/encounter_tables_narc.h"
        --map-headers "${game_source}/src/data/map_headers.h"
        --variant "${variant}"
        --narc "${hg_encounter_archive_dir}/${version}_enc_data.narc"
        --naix "${hg_encounter_archive_dir}/${version}_enc_data.naix")
endforeach()

# --- item data ---
# Original HeartGold item-data CSV -> NARC/NAIX pipeline.

file(GLOB hg_csv2bin_sources CONFIGURE_DEPENDS
    "${hg_tools}/csv2bin/*.cpp"
    "${hg_tools}/csv2bin/*.c")

if(NOT hg_csv2bin_sources)
    message(FATAL_ERROR "Original csv2bin sources not found")
endif()

add_executable(hg_csv2bin ${hg_csv2bin_sources})
target_compile_features(hg_csv2bin PRIVATE cxx_std_17)

set(hg_item_source "${game_source}/files/itemtool/itemdata")
set(hg_item_output "${PROJECT_BINARY_DIR}/generated/files/itemtool/itemdata")

set(hg_item_csv "${hg_item_source}/item_data.csv")
set(hg_item_manifest "${hg_item_source}/item_data.txt")
set(hg_item_narc "${hg_item_output}/item_data.narc")
set(hg_item_naix "${hg_item_output}/item_data.naix")

# The original manifest names the constants that csv2bin actually reads.
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${hg_item_manifest}")
file(STRINGS "${hg_item_manifest}" hg_item_columns REGEX "^[^:]+:[^:]+:[^:]+\\.h:")
set(hg_item_constants)
foreach(column IN LISTS hg_item_columns)
    string(REPLACE ":" ";" fields "${column}")
    list(GET fields 2 header)
    list(APPEND hg_item_constants "${game_source}/include/${header}")
endforeach()
list(REMOVE_DUPLICATES hg_item_constants)

add_custom_command(
    OUTPUT "${hg_item_narc}" "${hg_item_naix}"

    COMMAND "${CMAKE_COMMAND}" -E make_directory "${hg_item_output}"

    COMMAND $<TARGET_FILE:hg_csv2bin>
        compile
        "${hg_item_csv}"
        "${hg_item_narc}"
        "${hg_item_manifest}"
        -i "${game_source}/include"
        --pad 0xFF
        --naix

    DEPENDS
        hg_csv2bin
        "${hg_item_csv}"
        "${hg_item_manifest}"
        ${hg_item_constants}

    VERBATIM
)

add_custom_target(heartgold_item_data_assets
    DEPENDS "${hg_item_narc}" "${hg_item_naix}")

# --- mushi ---
# Original HeartGold Bug-Catching Contest data.
# Source CSV + manifest -> original csv2bin -> NitroFS binary.

set(hg_mushi_outputs)

foreach(stem IN ITEMS mushi_trainer mushi_encount)
    set(source "${game_source}/files/data/mushi/${stem}.csv")
    set(schema "${game_source}/files/data/mushi/${stem}.txt")
    set(output "${PROJECT_BINARY_DIR}/generated/files/data/mushi/${stem}.bin")

    add_custom_command(
        OUTPUT "${output}"
        COMMAND "${CMAKE_COMMAND}" -E make_directory
            "${PROJECT_BINARY_DIR}/generated/files/data/mushi"
        COMMAND $<TARGET_FILE:hg_csv2bin>
            compile "${source}" "${output}" "${schema}"
            -i "${game_source}/include"
        DEPENDS hg_csv2bin "${source}" "${schema}"
        VERBATIM)

    list(APPEND hg_mushi_outputs "${output}")
endforeach()

add_custom_target(heartgold_mushi_assets
    DEPENDS ${hg_mushi_outputs})

list(APPEND heartgold_asset_targets heartgold_mushi_assets)

# --- json binaries ---
# Original HeartGold JSON -> ARM assembly -> NitroFS binaries.

set(hg_json_binary_outputs)

function(hg_add_json_binary relative expected_sha1)
    set(source "${game_source}/${relative}.json")
    set(template "${game_source}/${relative}.json.txt")
    set(output "${PROJECT_BINARY_DIR}/generated/${relative}")

    if(relative MATCHES "pmtel_book$")
        set(output "${output}.dat")
    else()
        set(output "${output}.bin")
    endif()

    get_filename_component(output_dir "${output}" DIRECTORY)

    add_custom_command(
        OUTPUT "${output}"
        COMMAND "${Python3_EXECUTABLE}"
            "${hg_cmake_dir}/assets/asset_manifest.py" --task build_heartgold_json_binary
            --jsonproc "$<TARGET_FILE:hg_jsonproc>"
            --clang "${CMAKE_C_COMPILER}"
            --objcopy "${HG_ASSET_OBJCOPY}"
            --readelf "${HG_ASSET_READELF}"
            --source "${source}"
            --template "${template}"
            --output "${output}"
            --work-dir "${PROJECT_BINARY_DIR}/generated/json-binary-work"
            --game "${game_source}"
            --sha1 "${expected_sha1}"
        DEPENDS hg_jsonproc "${source}" "${template}"
            "${hg_cmake_dir}/assets/asset_manifest.py"
        VERBATIM)

    set(hg_json_binary_outputs
        ${hg_json_binary_outputs} "${output}"
        PARENT_SCOPE)
endfunction()

hg_add_json_binary(
    "files/tel/pmtel_book"
    "d3c4e790e1b02b3a905478a83aa3d2cd5fb13a57")

hg_add_json_binary(
    "files/fielddata/wazaoshie/waza_oshie"
    "2f72b525f5b1cbc7415fc6d055a469bd3a84dbc4")

add_custom_target(heartgold_json_binary_assets
    DEPENDS ${hg_json_binary_outputs})

list(APPEND heartgold_asset_targets heartgold_json_binary_assets)

# --- resdat ---
# Original sprite resource JSON/C data, compiled with its fixed DS record layout.
set(hg_resdat_source "${game_source}/files/data/resdat")
set(hg_resdat_template "${game_source}/files/data/resdat.json.txt")
set(hg_resdat_work "${PROJECT_BINARY_DIR}/generated/resdat")
set(hg_resdat_members "${PROJECT_BINARY_DIR}/generated/files/data/resdat")
set(hg_resdat_types "${hg_resdat_work}/resdat_types.h")
native_generate(resdat-types "${game_source}/include/sprite_resource.h" "${hg_resdat_types}"
    "${game_source}/include/sprite_resource_header.h")

file(GLOB hg_resdat_jsons CONFIGURE_DEPENDS "${hg_resdat_source}/*.json")
list(SORT hg_resdat_jsons)
list(LENGTH hg_resdat_jsons hg_resdat_count)
if(NOT hg_resdat_count EQUAL 90)
    message(FATAL_ERROR "Expected 90 original Resdat files, found ${hg_resdat_count}")
endif()
set(hg_resdat_bins)
set(hg_resdat_expected 0)
foreach(json IN LISTS hg_resdat_jsons)
    get_filename_component(stem "${json}" NAME_WE)
    if(NOT stem MATCHES "^resdat_[0-9]+$")
        message(FATAL_ERROR "Unexpected Resdat filename: ${stem}")
    endif()
    string(REGEX REPLACE "^resdat_0*" "" id "${stem}")
    if(id STREQUAL "")
        set(id 0)
    endif()
    if(NOT id EQUAL hg_resdat_expected)
        message(FATAL_ERROR "Non-contiguous Resdat member: ${stem}")
    endif()
    math(EXPR hg_resdat_expected "${hg_resdat_expected} + 1")
    set(c "${hg_resdat_work}/${stem}.c")
    set(obj "${hg_resdat_work}/${stem}.o")
    set(bin "${hg_resdat_members}/${stem}.bin")
    set(dep "${hg_resdat_work}/${stem}.d")
    hg_native_asset_record("${json}" "${bin}")
    list(APPEND hg_resdat_bins "${bin}")
endforeach()
hg_narc(heartgold_resdat_assets "data/resdat" "${hg_resdat_members}" ${hg_resdat_bins})

# --- zukan data ---
# Original Pokédex assembly data and original O2NARC for normal/Giratina forms.
set(hg_zukan_source "${game_source}/files/application/zukanlist/zkn_data/zukan_data")
set(hg_zukan_output "${PROJECT_BINARY_DIR}/generated/files/application/zukanlist/zkn_data")
set(hg_zukan_work "${PROJECT_BINARY_DIR}/generated/zukan_data")
set(hg_zukan_template "${hg_zukan_work}/zukan_data.json.txt")
native_generate(zukan-template "${hg_zukan_source}.json.txt" "${hg_zukan_template}")
set(hg_zukan_asm "${hg_zukan_work}/zukan_data.s")
add_custom_command(OUTPUT "${hg_zukan_asm}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${hg_zukan_work}" "${hg_zukan_output}"
    COMMAND $<TARGET_FILE:hg_jsonproc> "${hg_zukan_source}.json" "${hg_zukan_template}" "${hg_zukan_asm}"
    DEPENDS hg_jsonproc "${hg_zukan_source}.json" "${hg_zukan_template}"
    VERBATIM)
set(hg_zukan_archives)
foreach(form normal gira)
    set(flags -DPM_ASM)
    set(name zukan_data)
    if(form STREQUAL "gira")
        list(APPEND flags -DGIRA)
        set(name zukan_data_gira)
    endif()
    set(obj "${hg_zukan_work}/${name}.o")
    set(dep "${hg_zukan_work}/${name}.d")
    set(narc "${hg_zukan_output}/${name}.narc")
    set(naix "${hg_zukan_output}/${name}.naix")
    add_custom_command(OUTPUT "${narc}" "${naix}"
        BYPRODUCTS "${obj}"
        COMMAND "${CMAKE_C_COMPILER}" --target=armv5te-none-eabi -x assembler-with-cpp
            ${flags} -I "${game_source}/include" -I "${PROJECT_BINARY_DIR}/include"
            -MMD -MF "${dep}" -MQ "${narc}" -c "${hg_zukan_asm}" -o "${obj}"
        COMMAND $<TARGET_FILE:hg_o2narc> "${obj}" "${narc}" -N -p 0xFF
        DEPENDS "${hg_zukan_asm}" hg_o2narc
        DEPFILE "${dep}"
        VERBATIM)
    list(APPEND hg_zukan_archives "${narc}" "${naix}")
endforeach()
add_custom_target(heartgold_zukan_data_assets DEPENDS ${hg_zukan_archives})

# Original encounter JSON/template and O2NARC, including the original version-
# neutral NAIX spelling rule from zukan_enc.mk (HeartGold is the selected game).
set(hg_enc_source "${game_source}/files/application/zukanlist/zkn_data/zukan_enc")
set(hg_enc_work "${PROJECT_BINARY_DIR}/generated/zukan_enc")
set(hg_enc_template "${hg_enc_work}/zukan_enc.json.txt")
native_generate(zukan-enc-template "${hg_enc_source}.json.txt" "${hg_enc_template}" "${hg_enc_source}.mk")
set(hg_enc_asm "${hg_enc_work}/zukan_enc.s")
set(hg_enc_obj "${hg_enc_work}/zukan_enc_gold.o")
set(hg_enc_narc "${hg_zukan_output}/zukan_enc_gold.narc")
set(hg_enc_index "${hg_zukan_output}/zukan_enc_gold.naix")
set(hg_enc_neutral "${hg_zukan_output}/zukan_enc.naix")
add_custom_command(OUTPUT "${hg_enc_narc}" "${hg_enc_index}" "${hg_enc_neutral}"
    BYPRODUCTS "${hg_enc_asm}" "${hg_enc_obj}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${hg_enc_work}" "${hg_zukan_output}"
    COMMAND $<TARGET_FILE:hg_jsonproc> "${hg_enc_source}.json" "${hg_enc_template}" "${hg_enc_asm}"
    COMMAND "${CMAKE_C_COMPILER}" --target=armv5te-none-eabi -x assembler-with-cpp
        -DPM_ASM -c "${hg_enc_asm}" -o "${hg_enc_obj}"
    COMMAND $<TARGET_FILE:hg_o2narc> "${hg_enc_obj}" "${hg_enc_narc}" -n -p 0x00
    COMMAND "${Python3_EXECUTABLE}" -B "${hg_cmake_dir}/assets/asset_manifest.py" --task neutral_naix --input "${hg_enc_index}" --output "${hg_enc_neutral}"
    DEPENDS hg_jsonproc hg_o2narc "${hg_enc_source}.json" "${hg_enc_template}"
        "${hg_cmake_dir}/assets/asset_manifest.py" "${hg_enc_source}.mk"
    VERBATIM)
add_custom_target(heartgold_zukan_enc_assets DEPENDS "${hg_enc_narc}" "${hg_enc_index}" "${hg_enc_neutral}")

# --- manifest graphics ---
# Build original graphics archives from their original Makefile manifests.
# All conversions and staging happen in build/, never in the source tree.

function(hg_read_make_members result manifest variable)
    # Read the original Makefile manifest without modifying it.
    file(READ "${manifest}" contents)

    # Normalize CRLF and Makefile backslash-newline continuations.
    string(REPLACE "\r\n" "\n" contents "${contents}")
    string(REPLACE "\\\n" " " contents "${contents}")

    # Match one complete assignment, stopping at the next newline.
    string(REGEX MATCH
        "(^|\n)${variable}[ \t]*:=[ \t]*([^\n]*)"
        assignment "${contents}")

    if(NOT assignment)
        message(FATAL_ERROR
            "Missing original manifest variable ${variable}: ${manifest}")
    endif()

    set(values "${CMAKE_MATCH_2}")
    separate_arguments(paths UNIX_COMMAND "${values}")

    if(NOT paths)
        message(FATAL_ERROR
            "Empty original manifest variable ${variable}: ${manifest}")
    endif()

    set(members)
    foreach(member IN LISTS paths)
        get_filename_component(filename "${member}" NAME)
        if(filename STREQUAL "")
            message(FATAL_ERROR
                "Invalid original manifest entry: ${member}")
        endif()
        list(APPEND members "${filename}")
    endforeach()

    set(${result} "${members}" PARENT_SCOPE)
endfunction()

function(hg_manifest_graphics_archive
         target relative manifest member_variable expected_count
         eight_bit_variable four_bit_variable)

    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${manifest}")

    hg_read_make_members(members "${manifest}" "${member_variable}")

    list(LENGTH members count)
    if(NOT count EQUAL expected_count)
        message(FATAL_ERROR
            "${relative}: expected ${expected_count} resources, found ${count}")
    endif()

    set(sorted_members "${members}")
    list(SORT sorted_members)
    if(NOT "${members}" STREQUAL "${sorted_members}")
        message(FATAL_ERROR
            "${relative}: original resource order is not lexical")
    endif()

    set(eight_bit)
    set(four_bit)
    if(NOT "${eight_bit_variable}" STREQUAL "")
        hg_read_make_members(eight_bit "${manifest}" "${eight_bit_variable}")
    endif()
    if(NOT "${four_bit_variable}" STREQUAL "")
        hg_read_make_members(four_bit "${manifest}" "${four_bit_variable}")
    endif()

    set(source "${game_source}/files/${relative}")
    set(stage "${PROJECT_BINARY_DIR}/generated/files/${relative}")
    set(outputs)

    foreach(name IN LISTS members)
        set(input "${source}/${name}")
        set(output "${stage}/${name}")

        if(EXISTS "${input}")
            # Preserve original binary resources without re-encoding.
            hg_asset_host_job(graphics copy "${input}" "${output}")

        elseif(name MATCHES "\\.lz$")
            # Original graphics_files_rules.mk: %.lz: %
            string(REGEX REPLACE "\\.lz$" "" raw_name "${name}")
            set(raw "${source}/${raw_name}")
            if(NOT EXISTS "${raw}")
                message(FATAL_ERROR "Missing LZ source: ${raw}")
            endif()

            hg_asset_gfx("${raw}" "${output}")

        elseif(name MATCHES "\\.NCGR$")
            # PNG -> NCGR flags come from graphics_files_rules.mk,
            # with bit depth selected by the original archive manifest.
            string(REGEX REPLACE "\\.NCGR$" ".png" png_name "${name}")
            set(png "${source}/${png_name}")

            list(FIND eight_bit "${png_name}" index8)
            list(FIND four_bit "${png_name}" index4)

            if(NOT EXISTS "${png}")
                message(FATAL_ERROR "Missing original PNG: ${png}")
            endif()
            if((index8 EQUAL -1 AND index4 EQUAL -1)
               OR (NOT index8 EQUAL -1 AND NOT index4 EQUAL -1))
                message(FATAL_ERROR
                    "${name}: ambiguous original graphics conversion")
            endif()

            set(flags -version101 -sopc)
            if(NOT index8 EQUAL -1)
                list(APPEND flags -bitdepth 8)
            endif()

            hg_asset_gfx("${png}" "${output}" ${flags})

        else()
            message(FATAL_ERROR
                "${relative}: unsupported original member ${name}")
        endif()

        list(APPEND outputs "${output}")
    endforeach()

    # Existing implementation handles original .narcignore/.narcorder
    # metadata and emits both NARC and NAIX.
    hg_narc(${target} "${relative}" "${stage}" ${outputs})
endfunction()

# Original files/demo/opening/gs_opening.mk.
hg_manifest_graphics_archive(
    heartgold_gs_opening_assets
    "demo/opening/gs_opening"
    "${game_source}/files/demo/opening/gs_opening.mk"
    GSOPENING_FILES 106 "" "")

# Original files/demo/title/titledemo.mk.
hg_manifest_graphics_archive(
    heartgold_titledemo_assets
    "demo/title/titledemo"
    "${game_source}/files/demo/title/titledemo.mk"
    TITLEDEMO_DEPS 44
    TITLEDEMO_8BPP_PNGS TITLEDEMO_4BPP_PNGS)

# Extend the same staging/packing pipeline to the remaining overlay manifests.
# Python only reads the inspected Make expressions; original tools emit resources
# and their index headers. There is no independent index-header writer.
set(hg_manifest_reader "${hg_cmake_dir}/assets/asset_manifest.py")
set(hg_manifest_cmake "${PROJECT_BINARY_DIR}/generated/overlay-asset-plan.cmake")
execute_process(COMMAND "${Python3_EXECUTABLE}" -B "${hg_manifest_reader}"
    --root "${game_source}" --cmake "${hg_manifest_cmake}"
    OUTPUT_VARIABLE hg_manifest_plan COMMAND_ERROR_IS_FATAL ANY)
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${hg_manifest_reader}" "${game_source}/graphics_files_rules.mk")
file(CONFIGURE OUTPUT "${PROJECT_BINARY_DIR}/generated/overlay-asset-plan.json"
    CONTENT "${hg_manifest_plan}" @ONLY)
include("${hg_manifest_cmake}")
math(EXPR hg_archive_last "${hg_archive_count} - 1")
set(heartgold_overlay_index_targets)
foreach(a RANGE ${hg_archive_last})
    set(plan "${hg_manifest_header_${a}}")
    string(JSON relative GET "${plan}" relative)
    string(JSON manifest GET "${plan}" manifest)
    set(manifest "${game_source}/${manifest}")
    set(stage "${PROJECT_BINARY_DIR}/generated/files/${relative}")
    set(work "${PROJECT_BINARY_DIR}/generated/asset-work/${relative}")
    # Original Nitroarc excludes .*keep. Keep directory creation out of the
    # per-member conversion path while retaining missing-directory recovery.
    set(stage_ready "${stage}/.buildkeep")
    set(work_ready "${work}/.buildkeep")
    add_custom_command(OUTPUT "${stage_ready}" "${work_ready}"
        COMMAND "${CMAKE_COMMAND}" -E make_directory "${stage}" "${work}"
        COMMAND "${CMAKE_COMMAND}" -E touch "${stage_ready}" "${work_ready}"
        VERBATIM)
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${manifest}")
    # Track wildcard inventory changes without running Make or writing upstream.
    file(GLOB original_inventory CONFIGURE_DEPENDS "${game_source}/files/${relative}/*")
    set(recipe_deps "${manifest}" "${game_source}/graphics_files_rules.mk" "${hg_manifest_reader}")
    set(count "${hg_manifest_step_count_${a}}")
    math(EXPR last "${count} - 1")
    foreach(i RANGE ${last})
        set(step "${hg_manifest_step_${a}_${i}}")
        string(JSON name GET "${step}" name)
        string(JSON kind GET "${step}" kind)
        string(JSON input GET "${step}" input)
        string(JSON generated ERROR_VARIABLE no_generated GET "${step}" generated)
        if(NOT no_generated)
            set(input "${stage}/${input}")
        endif()
        set(output "${stage}/${name}")
        set(flags)
        string(JSON nflags LENGTH "${step}" flags)
        if(nflags GREATER 0)
            math(EXPR flag_last "${nflags} - 1")
            foreach(f RANGE ${flag_last})
                string(JSON flag GET "${step}" flags ${f})
                list(APPEND flags "${flag}")
            endforeach()
        endif()
        if(kind STREQUAL "copy")
            hg_asset_host_job(graphics copy "${input}" "${output}")
        elseif(kind STREQUAL "gfx")
            hg_asset_gfx("${input}" "${output}" ${flags})
        elseif(kind STREQUAL "json-asm")
            hg_native_asset_record("${input}" "${output}")
        else()
            message(FATAL_ERROR "Unsupported original resource kind: ${kind}")
        endif()
    endforeach()
    set(members)
    foreach(name IN LISTS hg_manifest_members_${a})
        list(APPEND members "${stage}/${name}")
    endforeach()
    string(MAKE_C_IDENTIFIER "heartgold_${relative}_assets" target)
    string(JSON archive_relative ERROR_VARIABLE unversioned GET "${plan}" archive_relative)
    if(unversioned)
        set(archive_relative "${relative}")
    endif()
    hg_narc(${target} "${archive_relative}" "${stage}" ${members} ${recipe_deps})
    list(APPEND heartgold_overlay_index_targets ${target})
    if(NOT archive_relative STREQUAL relative)
        set(versioned "${PROJECT_BINARY_DIR}/generated/files/${archive_relative}.naix")
        set(neutral "${PROJECT_BINARY_DIR}/generated/files/${relative}.naix")
        add_custom_command(OUTPUT "${neutral}"
            COMMAND "${Python3_EXECUTABLE}" -B "${hg_cmake_dir}/assets/asset_manifest.py" --task neutral_naix --input "${versioned}" --output "${neutral}"
            DEPENDS "${versioned}" "${hg_cmake_dir}/assets/asset_manifest.py"
            VERBATIM)
        add_custom_target(${target}_neutral DEPENDS "${neutral}")
        # File dependencies alone duplicate producer rules across Make targets.
        add_dependencies(${target}_neutral ${target})
        list(APPEND heartgold_overlay_index_targets ${target}_neutral)
    endif()
endforeach()


# The original sound manifest identifies an existing SDAT; it is not generated
# from playback code or dependent on the historical DS linker.
set(sound_manifest "${game_source}/files/data/sound/sound_data.mk")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${sound_manifest}")
file(STRINGS "${sound_manifest}" sound_declaration REGEX "^SDAT := files/[^ ]+\\.sdat$")
if(NOT sound_declaration)
    message(FATAL_ERROR "Original sound archive manifest changed")
endif()
string(REGEX REPLACE "^SDAT := files/" "" sound_relative "${sound_declaration}")
set(sound_output "${PROJECT_BINARY_DIR}/generated/files/${sound_relative}")
get_filename_component(sound_parent "${sound_output}" DIRECTORY)
hg_asset_host_job(graphics copy "${game_source}/files/${sound_relative};${sound_manifest}" "${sound_output}")
add_custom_target(heartgold_sound_archive_assets DEPENDS "${sound_output}")
list(APPEND heartgold_asset_targets
    heartgold_sound_archive_assets
    heartgold_mapmatrix_assets heartgold_msg_assets heartgold_otherpoke_assets
    heartgold_sbox_assets heartgold_camera_assets heartgold_preview_assets
    heartgold_record_assets heartgold_plist_assets heartgold_item_icon_assets
    heartgold_namein_assets heartgold_ppark_assets heartgold_zone_event_assets
    heartgold_script_assets heartgold_encounter_assets heartgold_item_data_assets
    heartgold_resdat_assets heartgold_zukan_data_assets
    heartgold_gs_opening_assets heartgold_titledemo_assets
    heartgold_zukan_enc_assets ${heartgold_overlay_index_targets})
add_custom_target(heartgold_overlay_index_assets
    DEPENDS heartgold_zukan_enc_assets ${heartgold_overlay_index_targets})
add_custom_target(assets DEPENDS ${heartgold_asset_targets})
set(heartgold_compile_asset_targets ${heartgold_asset_targets})
list(REMOVE_ITEM heartgold_compile_asset_targets heartgold_script_assets
    heartgold_zone_event_assets heartgold_sound_archive_assets)
list(APPEND heartgold_compile_asset_targets heartgold_scr_seq_assets_index
    heartgold_move_script_assets_index heartgold_subscript_assets_index
    heartgold_zone_event_assets_index)

# Recover the proven native CARD image from original resource names and the
# declared asset outputs. No checkpoint manifest or compiled input participates.
set(HEARTGOLD_ARM9_OVERLAY_SPEC "" CACHE FILEPATH
    "Validated original ARM9 overlay table specification")
set(hg_cartridge_overlay_args)
if(HEARTGOLD_ARM9_OVERLAY_SPEC)
    if(NOT EXISTS "${HEARTGOLD_ARM9_OVERLAY_SPEC}")
        message(FATAL_ERROR
            "ARM9 overlay specification does not exist: ${HEARTGOLD_ARM9_OVERLAY_SPEC}")
    endif()
    list(APPEND hg_cartridge_overlay_args
        --arm9-overlay-spec "${HEARTGOLD_ARM9_OVERLAY_SPEC}")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
        "${HEARTGOLD_ARM9_OVERLAY_SPEC}")
endif()
set(hg_cartridge_script "${hg_cmake_dir}/source_cartridge.py")
set(hg_cartridge "${PROJECT_BINARY_DIR}/cartridge/heartgold-source-cartridge.nds")
set(hg_cartridge_manifest "${PROJECT_BINARY_DIR}/cartridge/cartridge-manifest.json")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${hg_cartridge_script}" "${game_source}/filesystem.mk")
execute_process(COMMAND "${Python3_EXECUTABLE}" -B "${hg_cartridge_script}"
    ${hg_cartridge_overlay_args}
    --game "${game_source}" --generated "${PROJECT_BINARY_DIR}/generated/files"
    --output "${hg_cartridge}" --manifest "${hg_cartridge_manifest}" --plan
    OUTPUT_VARIABLE hg_cartridge_plan COMMAND_ERROR_IS_FATAL ANY)
string(JSON hg_cartridge_count LENGTH "${hg_cartridge_plan}")
math(EXPR hg_cartridge_last "${hg_cartridge_count} - 1")
set(hg_cartridge_inputs)
foreach(i RANGE ${hg_cartridge_last})
    string(JSON input GET "${hg_cartridge_plan}" ${i} source)
    list(APPEND hg_cartridge_inputs "${input}")
endforeach()
add_custom_command(OUTPUT "${hg_cartridge}" "${hg_cartridge_manifest}"
    COMMAND "${Python3_EXECUTABLE}" -B "${hg_cartridge_script}"
        --game "${game_source}" --generated "${PROJECT_BINARY_DIR}/generated/files"
        --output "${hg_cartridge}" --manifest "${hg_cartridge_manifest}"
    DEPENDS "${hg_cartridge_script}" "${game_source}/filesystem.mk" ${hg_cartridge_inputs}
    VERBATIM)
add_custom_target(heartgold_cartridge DEPENDS "${hg_cartridge}" "${hg_cartridge_manifest}")
# Resource targets own their producer rules. Keep the file dependencies above
# for invalidation, but do not copy every conversion into the cartridge target.
add_dependencies(heartgold_cartridge ${heartgold_asset_targets})
foreach(name source_cartridge)
    hg_python_test(${name} test_${name}.py)
    set_tests_properties(${name} PROPERTIES ENVIRONMENT "HEARTGOLD_TEST_BINARY_DIR=${PROJECT_BINARY_DIR}")
endforeach()
hg_python_test(elf_reader test_elf_reader.py
    --tool $<TARGET_FILE:hg_o2narc> --work "${PROJECT_BINARY_DIR}")
hg_python_test(asset_indices test_asset_indices.py
    --build "${PROJECT_BINARY_DIR}" --tool $<TARGET_FILE:hg_nitroarc>)
set_tests_properties(asset_indices PROPERTIES TIMEOUT 300)

hg_python_test(resident_wifi_constants test_wifi_constants.py
    --game "${game_source}" --build "${PROJECT_BINARY_DIR}"
    --object "$<TARGET_OBJECTS:heartgold_wifi_constants>"
    --compiler "${CMAKE_C_COMPILER}" --objcopy "${HG_ASSET_OBJCOPY}"
    --readelf "${HG_ASSET_READELF}")
add_dependencies(heartgold_main ${heartgold_compile_asset_targets})
add_dependencies(heartgold_intro_title ${heartgold_compile_asset_targets})
add_executable(heartgold "${PROJECT_SOURCE_DIR}/tests/start_game.c")
# Validate the actual executable and its resident bindings during the build's
# tests. macOS assesses newly linked images here, before the interactive launch.
add_test(NAME native_game_startup COMMAND heartgold --check-startup)
set_tests_properties(native_game_startup PROPERTIES TIMEOUT 30
    FIXTURES_REQUIRED shared_native_state
    ENVIRONMENT "HEARTGOLD_CARTRIDGE=not-a-runtime-input;HEARTGOLD_SAVE=not-a-runtime-input;HEARTGOLD_FIRMWARE=not-a-runtime-input"
    PASS_REGULAR_EXPRESSION "Native startup check: resident images and every binding verified"
    FAIL_REGULAR_EXPRESSION "HeartGold save:;HeartGold desktop ready:;HeartGold graphics:")
set(hg_startup_stamp "${PROJECT_BINARY_DIR}/native-overlays/startup-ready.stamp")
set(hg_icon_stamp "${PROJECT_BINARY_DIR}/native-overlays/icon-ready.stamp")
add_custom_command(OUTPUT "${hg_icon_stamp}"
    # Cosmetic failure remains optional, as in the original build.sh hook.
    COMMAND /bin/sh -c "/usr/bin/osascript -l JavaScript \"$1\" \"$2\" \"$3\" || :" icon
        "${PROJECT_SOURCE_DIR}/hardware_drivers/os/app_icon.js"
        "${PROJECT_SOURCE_DIR}/hardware_drivers/os/assets/icon.jpg" "$<TARGET_FILE:heartgold>"
    COMMAND "${CMAKE_COMMAND}" -E touch "${hg_icon_stamp}"
    DEPENDS heartgold "${PROJECT_SOURCE_DIR}/hardware_drivers/os/app_icon.js"
        "${PROJECT_SOURCE_DIR}/hardware_drivers/os/assets/icon.jpg"
    COMMENT "Applying the HeartGold icon before launch validation" VERBATIM)
add_custom_command(OUTPUT "${hg_startup_stamp}"
    COMMAND "${CMAKE_COMMAND}" -E time "$<TARGET_FILE:heartgold>" --check-startup
    COMMAND "${CMAKE_COMMAND}" -E touch "${hg_startup_stamp}"
    DEPENDS heartgold "${hg_icon_stamp}"
    COMMENT "Validating first launch without opening runtime inputs or a window" VERBATIM)
add_custom_target(heartgold_startup_ready ALL DEPENDS "${hg_startup_stamp}")
# Payload completion remains required for the complete executable build, but
# independent compiler work no longer waits for script/event payload bytes.
add_dependencies(heartgold assets)
target_compile_definitions(heartgold PRIVATE
    HG_DEFAULT_FIRMWARE_PATH="${PROJECT_SOURCE_DIR}/local-runtime/firmware.bin")
target_link_libraries(heartgold PRIVATE heartgold_main nitro_sdk)
hg_python_test(script_conversion test_scripts.py --work "${PROJECT_BINARY_DIR}")
hg_python_test(asset_scheduling test_asset_scheduling.py --build "${PROJECT_BINARY_DIR}")
hg_python_test(native_adaptations test_native_sources.py --work "${PROJECT_BINARY_DIR}")
add_test(NAME lldb_training_profiles COMMAND "${Python3_EXECUTABLE}" -B -m unittest
    discover -s "${PROJECT_SOURCE_DIR}/tests" -p "test_hg_*.py")
set_tests_properties(lldb_training_profiles PROPERTIES TIMEOUT 30)
hg_python_test(native_source_batch test_native_source_batch.py)
add_executable(test_native_sound_files tests/test_native_sound_files.c)
target_link_libraries(test_native_sound_files PRIVATE nitro_sdk)
target_compile_options(test_native_sound_files PRIVATE -UNDEBUG)
add_test(NAME native_sound_files COMMAND test_native_sound_files "${game_source}/files/data/sound/gs_sound_data.sdat")
add_executable(test_native_g3_dictionary "${PROJECT_SOURCE_DIR}/tests/test_native_g3_dictionary.c"
    "${native_root}/lib/NitroSystem/src/g3d_model.c"
    "${native_root}/lib/NitroSystem/src/g3d_res_struct_accessor.c")
target_link_libraries(test_native_g3_dictionary PRIVATE nitro_sdk)
target_include_directories(test_native_g3_dictionary PRIVATE "${native_root}/lib/include")
target_compile_options(test_native_g3_dictionary PRIVATE -UNDEBUG "-idirafter${game_source}/lib/include")
add_dependencies(test_native_g3_dictionary heartgold_native_headers)
add_test(NAME native_g3_dictionary COMMAND test_native_g3_dictionary
    "${game_source}/files/demo/opening/gs_opening/gs_opening_00000103.NSBMD"
    "${game_source}/files/demo/opening/gs_opening/gs_opening_00000100.NSBMD"
    "${game_source}/files/demo/opening/gs_opening/gs_opening_00000097.NSBMD")
add_executable(test_sound "${PROJECT_SOURCE_DIR}/tests/test_sound.c"
    "${native_root}/lib/NitroSystem/src/snd_arc.c")
target_link_libraries(test_sound PRIVATE nitro_sdk)
target_include_directories(test_sound PRIVATE "${native_root}/lib/include")
target_compile_options(test_sound PRIVATE
    "-idirafter${game_source}/lib/include"
    -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_sound PRIVATE -fsanitize=address,undefined)
add_dependencies(test_sound heartgold_native_headers)
add_test(NAME sound_data COMMAND test_sound "${game_source}/files/data/sound/gs_sound_data.sdat")
set_tests_properties(sound_data PROPERTIES ENVIRONMENT "ASAN_OPTIONS=detect_leaks=0")

# Typed native storage for the sound labels owned by the original main image.
set(sound_storage_sources)
foreach(object nnsys_g3d_snd_bss nnsys_snd_arc_strm_bss nnsys_g2d_bss)
    set(output "${native_root}/lib/asm/${object}.c")
    native_generate(native-storage "${game_source}/lib/asm/${object}.s" "${output}"
        "${game_source}/lib/include/nnsys/snd_internal.h"
        "${game_source}/lib/include/nnsys/snd_arc_internal.h"
        "${game_source}/lib/include/nnsys/snd_arc_strm_internal.h"
        "${game_source}/lib/include/nnsys/g2d_internal.h"
        "${game_source}/lib/include/nnsys/g2d_renderer_internal.h"
        "${game_source}/lib/include/nnsys/g3d_render_internal.h"
        "${game_source}/lib/include/nnsys/g3d_util_internal.h"
        "${game_source}/lib/include/nnsys/g3d_anm_mat_internal.h"
        "${game_source}/main.lsf")
    list(APPEND sound_storage_sources "${output}")
endforeach()
add_library(heartgold_sound_storage STATIC ${sound_storage_sources})
target_link_libraries(heartgold_sound_storage PRIVATE nitro_sdk)
# Original nitro_link_order.json places the empty alias_d750 section immediately
# before SND_util's snd_decibel section: both names identify the same s16[128].
# Use the already emitted SDK table, preserving one owner and identical addresses.
target_link_options(heartgold_sound_storage INTERFACE
    "LINKER:-alias,_SNDi_DecibelTable,__0210D750")
target_include_directories(heartgold_sound_storage PRIVATE "${native_root}/lib/include")
target_compile_options(heartgold_sound_storage PRIVATE "-idirafter${game_source}/lib/include")
add_dependencies(heartgold_sound_storage heartgold_native_headers fx_constants)
target_link_libraries(test_sound PRIVATE heartgold_sound_storage)
target_link_libraries(heartgold_main PUBLIC heartgold_sound_storage)
add_executable(test_sound_storage "${PROJECT_SOURCE_DIR}/tests/test_sound_storage.c")
target_link_libraries(test_sound_storage PRIVATE heartgold_sound_storage nitro_sdk)
target_include_directories(test_sound_storage PRIVATE "${native_root}/lib/include")
target_compile_options(test_sound_storage PRIVATE "-idirafter${game_source}/lib/include" -O2)
add_dependencies(test_sound_storage heartgold_native_headers)
add_test(NAME sound_storage COMMAND test_sound_storage)


# HG_WM_39_PRODUCTION_ADMISSION
# Preserve original source bodies; no synthetic WM/WVR implementations.
foreach(_wm_member wm_core wm_settings wvr)
    set(_wm_source "${native_root}/lib/NitroSDK/src/${_wm_member}.c")
    if(EXISTS "${_wm_source}")
        target_sources(heartgold_main PRIVATE "${_wm_source}")
        message(STATUS "HG WM production source: ${_wm_source}")
    endif()
endforeach()

# Exercise the public resource ABI with original, immutable cartridge bytes.
set(resource_fixtures "${PROJECT_BINARY_DIR}/resource-abi-fixtures")
add_custom_command(OUTPUT "${resource_fixtures}/manifest.json" "${resource_fixtures}/wild_vblank.inc"
    COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/tools/audit_nitro_resources.py" --output "${resource_fixtures}"
    DEPENDS "${PROJECT_SOURCE_DIR}/tools/audit_nitro_resources.py"
        "${game_source}/src/field/encounter_effect_wild.c" VERBATIM)
add_custom_target(resource_abi_fixtures DEPENDS "${resource_fixtures}/manifest.json" "${resource_fixtures}/wild_vblank.inc")
add_executable(test_resource_abi "${PROJECT_SOURCE_DIR}/tests/test_resource_abi.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/g2d/resource_native.c"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/g2d/nanr_decode.c"
    "${native_root}/lib/NitroSystem/src/g2d_load.c"
    "${native_root}/lib/NitroSystem/src/g2d_font_load.c"
    "${native_root}/lib/NitroSystem/src/g3d_res_struct_accessor.c")
target_link_libraries(test_resource_abi PRIVATE nitro_sdk)
target_include_directories(test_resource_abi PRIVATE "${native_root}/lib/include" "${game_source}/include" "${PROJECT_SOURCE_DIR}/hardware_drivers" "${resource_fixtures}")
target_compile_options(test_resource_abi PRIVATE -UNDEBUG "-idirafter${game_source}/lib/include" -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_resource_abi PRIVATE -fsanitize=address,undefined)
add_dependencies(test_resource_abi heartgold_native_headers resource_abi_fixtures)
add_test(NAME resource_abi COMMAND test_resource_abi "${resource_fixtures}")
