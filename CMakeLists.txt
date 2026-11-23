cmake_minimum_required(VERSION 3.30)
project(heartgold_silicon LANGUAGES C CXX)
# Source and ABI regression tests inspect the actual compiler invocations.
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# --- 1. Pinned repositories ---------------------------------------------------
set(HEARTGOLD_URL https://github.com/ctrl-cheeb-del/pokeheartgold.git)
set(HEARTGOLD_COMMIT 6d2947303134256e90144b6aaedc5c3cf6a593d2)
set(LIBNTR_URL https://github.com/masonmcbride/libntr.git)
set(LIBNTR_COMMIT 7660df9f51ad72ec80e6512d2a7bb5ac6ed96c88)

# --- 2. Native Apple toolchain ------------------------------------------------
if(NOT APPLE OR NOT CMAKE_HOST_SYSTEM_PROCESSOR STREQUAL "arm64"
    OR NOT CMAKE_C_COMPILER_ID STREQUAL "AppleClang"
    OR NOT CMAKE_CXX_COMPILER_ID STREQUAL "AppleClang")
    message(FATAL_ERROR "Use native Apple Clang on Apple Silicon")
endif()

set(CMAKE_OSX_ARCHITECTURES arm64)
find_package(Git REQUIRED)
file(MAKE_DIRECTORY "${PROJECT_SOURCE_DIR}/upstream")
find_library(COREFOUNDATION CoreFoundation REQUIRED)

# --- 3. Safe, offline-capable source checkouts ---------------------------------
function(dependency name url revision)
    set(source "${PROJECT_SOURCE_DIR}/upstream/${name}")
    set(head "")
    if(EXISTS "${source}")
        if(NOT EXISTS "${source}/.git")
            message(FATAL_ERROR "${source} is not a managed Git checkout; move it aside")
        endif()
        execute_process(
            COMMAND "${GIT_EXECUTABLE}" -C "${source}" rev-parse HEAD
            OUTPUT_VARIABLE head OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY
        )
        if(NOT head STREQUAL revision)
            execute_process(
                COMMAND "${GIT_EXECUTABLE}" -C "${source}" status --porcelain --untracked-files=all
                OUTPUT_VARIABLE dirty COMMAND_ERROR_IS_FATAL ANY
            )
            if(dirty)
                message(FATAL_ERROR "${source} has local changes. Commit or move them aside before changing its pin.")
            endif()
        endif()
    else()
        execute_process(
            COMMAND "${GIT_EXECUTABLE}" clone --no-checkout --no-tags --no-recurse-submodules "${url}" "${source}"
            RESULT_VARIABLE failed ERROR_VARIABLE error
        )
        if(failed)
            message(FATAL_ERROR "Cannot clone ${name} from ${url} (${failed}): ${error}. Check network access; existing checkouts are never recloned.")
        endif()
    endif()
    if(NOT head STREQUAL revision)
        execute_process(
            COMMAND "${GIT_EXECUTABLE}" -C "${source}" cat-file -e "${revision}^{commit}"
            RESULT_VARIABLE missing OUTPUT_QUIET ERROR_QUIET
        )
        if(missing)
            execute_process(
                COMMAND "${GIT_EXECUTABLE}" -C "${source}" fetch --no-tags --no-recurse-submodules "${url}" "${revision}"
                RESULT_VARIABLE failed ERROR_VARIABLE error
            )
            if(failed)
                message(FATAL_ERROR "Cannot fetch ${name} commit ${revision}: ${error}. Check the pin and network access; the working tree was not switched.")
            endif()
        endif()
        execute_process(
            COMMAND "${GIT_EXECUTABLE}" -C "${source}" checkout --no-overwrite-ignore --detach "${revision}"
            COMMAND_ERROR_IS_FATAL ANY
        )
    endif()
    execute_process(
        COMMAND "${GIT_EXECUTABLE}" -C "${source}" rev-parse HEAD
        OUTPUT_VARIABLE actual OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY
    )
    if(NOT actual STREQUAL revision)
        message(FATAL_ERROR "${name}: expected ${revision}, found ${actual}")
    endif()
    execute_process(COMMAND "${GIT_EXECUTABLE}" -C "${source}" status --porcelain --untracked-files=all
        OUTPUT_VARIABLE dirty COMMAND_ERROR_IS_FATAL ANY)
    if(dirty)
        message(FATAL_ERROR "${name} must match its pinned commit with a clean working tree; existing changes are preserved.")
    endif()

endfunction()

dependency(pokeheartgold "${HEARTGOLD_URL}" "${HEARTGOLD_COMMIT}")
dependency(libntr "${LIBNTR_URL}" "${LIBNTR_COMMIT}")

# --- 4. Source roots ---------------------------------------------------------
file(REAL_PATH "${PROJECT_SOURCE_DIR}/upstream/pokeheartgold" game_source)
file(REAL_PATH "${PROJECT_SOURCE_DIR}/upstream/libntr" ntr_source)
# --- 5. Fixed-point constants: original C generator, libntr's pinned CSV --------
set(fx_tool "${game_source}/tools/gen_fx_consts")
add_executable(gen_fx_consts "${fx_tool}/main.c" "${fx_tool}/fx_data.c" "${fx_tool}/fx_encode.c")
target_compile_definitions(gen_fx_consts PRIVATE SOURCE_DIR="${ntr_source}/gen/nitro/fx"
    HG_GAME_REVISION="${HEARTGOLD_COMMIT}")
set(fx_header "${PROJECT_BINARY_DIR}/include/nitro/fx/fx_const.h")
add_custom_command(OUTPUT "${fx_header}"
    COMMAND "${CMAKE_COMMAND}" -E make_directory "${PROJECT_BINARY_DIR}/include/nitro/fx"
    # The original tool derives its C guard from argv[1]; keep that path relative.
    COMMAND $<TARGET_FILE:gen_fx_consts> include/nitro/fx/fx_const.h
    DEPENDS gen_fx_consts "${ntr_source}/gen/nitro/fx/fx_const.csv"
    WORKING_DIRECTORY "${PROJECT_BINARY_DIR}"
    VERBATIM)
add_custom_target(fx_constants DEPENDS "${fx_header}")

# --- 6. Native host services --------------------------------------------------
add_library(native_host STATIC hardware_drivers/cartridge.c hardware_drivers/backup.c hardware_drivers/os/os.c hardware_drivers/wireless/mb_native.c)
target_sources(native_host PRIVATE hardware_drivers/wireless/native_network.c)
target_include_directories(native_host PUBLIC "${PROJECT_SOURCE_DIR}/hardware_drivers/wireless")
target_include_directories(native_host PUBLIC "${ntr_source}/include")
target_link_libraries(native_host PUBLIC "${COREFOUNDATION}")
add_library(nitro_config INTERFACE)
target_compile_features(nitro_config INTERFACE c_std_11)
target_compile_definitions(nitro_config INTERFACE
    SDK_PORT SDK_AARCH64 SDK_BUILD_MACOS SDK_64BIT SDK_NATIVE_G3 SDK_VERSION_MAJOR=4
    # Use the original source's sizeof-based sprite animation storage. The DS
    # 29-word buffer cannot contain the native pointer-bearing records.
    BUGFIX_SPRITE_ANIM_SIZE
    HG_LIBNTR_REVISION="${LIBNTR_COMMIT}"
    SDK_CW_FORCE_EXPORT_SUPPORT SDK_TS SDK_4M SDK_FINALROM NNS_FINALROM _NITRO)
target_compile_options(nitro_config INTERFACE -fno-common)
target_include_directories(nitro_config INTERFACE "${ntr_source}/include" "${PROJECT_BINARY_DIR}/include")
target_include_directories(nitro_config INTERFACE "${PROJECT_SOURCE_DIR}/hardware_drivers/firmware")

# Native Metal raster target: an actual offscreen GPU pipeline, not a simulator
# G3SIM symbol shim. DS command/state translation is integrated separately.
enable_language(OBJCXX)
find_library(HG_METAL_FRAMEWORK Metal REQUIRED)
find_library(HG_FOUNDATION_FRAMEWORK Foundation REQUIRED)
find_library(HG_SECURITY_FRAMEWORK Security REQUIRED)
target_sources(native_host PRIVATE hardware_drivers/wireless/native_http.mm hardware_drivers/wireless/native_http_trust.mm)
target_sources(native_host PRIVATE hardware_drivers/wireless/local_plaza_join.mm)
set_source_files_properties(hardware_drivers/wireless/local_plaza_join.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
set_source_files_properties(hardware_drivers/wireless/native_http.mm hardware_drivers/wireless/native_http_trust.mm PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
target_link_libraries(native_host PUBLIC "${HG_FOUNDATION_FRAMEWORK}" "${HG_SECURITY_FRAMEWORK}")
find_library(HG_APPKIT_FRAMEWORK AppKit REQUIRED)
find_library(HG_AUDIOTOOLBOX_FRAMEWORK AudioToolbox REQUIRED)
add_library(hg_desktop STATIC hardware_drivers/os/desktop.mm)
target_compile_options(hg_desktop PRIVATE -fobjc-arc)
target_compile_features(hg_desktop PRIVATE cxx_std_17)
target_include_directories(hg_desktop PUBLIC "${ntr_source}/include")
target_link_libraries(hg_desktop PUBLIC "${HG_APPKIT_FRAMEWORK}" "${HG_AUDIOTOOLBOX_FRAMEWORK}")
add_library(hg_metal_raster STATIC hardware_drivers/metal/metal_raster.mm)
target_include_directories(hg_metal_raster PUBLIC "${PROJECT_SOURCE_DIR}/hardware_drivers/metal")
target_compile_options(hg_metal_raster PRIVATE -fobjc-arc)
target_link_libraries(hg_metal_raster PUBLIC
    "${HG_METAL_FRAMEWORK}" "${HG_FOUNDATION_FRAMEWORK}")

add_library(hg_g3_metal STATIC hardware_drivers/metal/g3_metal.mm)
target_include_directories(hg_g3_metal PUBLIC "${ntr_source}/include")
target_compile_features(hg_g3_metal PRIVATE cxx_std_17)
target_compile_options(hg_g3_metal PRIVATE -fobjc-arc)
target_link_libraries(hg_g3_metal PUBLIC "${HG_METAL_FRAMEWORK}" "${HG_FOUNDATION_FRAMEWORK}")

# --- 7. Native SDK components (reuse pinned source manifests, not Meson) -------
function(ntr_library target)
    add_library(${target} STATIC ${ARGN})
    target_link_libraries(${target} PUBLIC nitro_config native_host)
    target_compile_options(${target} PRIVATE -include "${ntr_source}/include/pch/nitro_pch.h")
    add_dependencies(${target} fx_constants)
    set_target_properties(${target} PROPERTIES ARCHIVE_OUTPUT_DIRECTORY "${PROJECT_BINARY_DIR}/libntr")
endfunction()

add_library(nitro_sdk INTERFACE)
foreach(component os mi pxi ctrdg spi std card cp fx fs math dgt rtc gx snd)
    set(directory "${ntr_source}/libraries/${component}")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${directory}/src/meson.build")
    file(READ "${directory}/src/meson.build" manifest)
    string(REGEX MATCH "lib${component}_srcs = files\\(([^)]*)\\)" declaration "${manifest}")
    if(NOT declaration)
        message(FATAL_ERROR "Source manifest changed for ${component}; inspect the pinned revision")
    endif()
    string(REGEX MATCH "if\\(sdk_version_major == 4\\)[ \t\r\n]*lib${component}_srcs \\+= files\\(([^)]*)\\)" additions "${manifest}")
    string(APPEND declaration "${additions}")
    string(REGEX MATCHALL "'[^']+\\.c'" names "${declaration}")
    set(sources)
    foreach(name IN LISTS names)
        string(REPLACE "'" "" name "${name}")
        list(APPEND sources "${directory}/src/${name}")
    endforeach()
    ntr_library(ntr_${component} ${sources})
    if(component STREQUAL "snd")
        target_sources(ntr_snd PRIVATE "${ntr_source}/libraries/snd/src/snd_native_storage.c")
    endif()
    if(component STREQUAL "mi")
        target_sources(ntr_mi PRIVATE hardware_drivers/os/mi.c)
    endif()
    target_include_directories(ntr_${component} PRIVATE "${directory}/include")
    target_link_libraries(nitro_sdk INTERFACE ntr_${component})
endforeach()

# HG_NATIVE_FRAME_ADAPTATION_BEGIN
set(HG_NATIVE_FRAME_INPUT
    "${ntr_source}/libraries/sim/src/native/sim_frame.cpp")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${HG_NATIVE_FRAME_INPUT}")
file(SHA256 "${HG_NATIVE_FRAME_INPUT}" HG_NATIVE_FRAME_SHA256)
if(NOT HG_NATIVE_FRAME_SHA256 STREQUAL "4eb24d5c05325671f1fea802b33ea3d9b9ad6777abe45c55347e832e104165ba")
    message(FATAL_ERROR "Native frame scheduler upstream drift")
endif()
file(READ "${HG_NATIVE_FRAME_INPUT}" HG_NATIVE_FRAME_TEXT)

string(REPLACE [=[static bool dispatching_vblank;]=] [=[static bool dispatching_vblank;
static bool rendering_frame;]=] HG_NATIVE_FRAME_TEXT "${HG_NATIVE_FRAME_TEXT}")

string(REPLACE [=[if (dispatching_vblank || OS_GetCpsrIrq() || !next_vblank) return;]=] [=[if (dispatching_vblank || rendering_frame || OS_GetCpsrIrq() || !next_vblank) return;]=] HG_NATIVE_FRAME_TEXT "${HG_NATIVE_FRAME_TEXT}")

string(REPLACE [=[if (monotonic_nanoseconds() >= next_vblank) dispatch_vblank();]=] [=[if (monotonic_nanoseconds() >= next_vblank) {
        SIM_PreRenderVBlank();
        SIM_Render(nullptr);
        SIM_PostRenderVBlank();
    }]=] HG_NATIVE_FRAME_TEXT "${HG_NATIVE_FRAME_TEXT}")

string(REPLACE [=[extern "C" void *SIM_Render(void *arg)
{]=] [=[extern "C" void *SIM_Render(void *arg)
{
    if (rendering_frame) return arg;
    rendering_frame = true;]=] HG_NATIVE_FRAME_TEXT "${HG_NATIVE_FRAME_TEXT}")

string(REPLACE [=[    dispatch_vblank();
    return arg;
}]=] [=[    dispatch_vblank();
    rendering_frame = false;
    return arg;
}]=] HG_NATIVE_FRAME_TEXT "${HG_NATIVE_FRAME_TEXT}")

file(MAKE_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}/native")
file(WRITE "${CMAKE_CURRENT_BINARY_DIR}/native/hg_sim_frame.cpp"
    "${HG_NATIVE_FRAME_TEXT}")
# HG_NATIVE_FRAME_ADAPTATION_END

ntr_library(ntr_sim_state
    "${ntr_source}/libraries/sim/src/sim_vars.c"
    "${ntr_source}/libraries/sim/src/sim_assert.c"
    "${ntr_source}/libraries/sim/src/queue.c"
    "${ntr_source}/libraries/sim/src/native/g3_math.c"
    "${ntr_source}/libraries/sim/src/native/g3_state.cpp"
    "${ntr_source}/libraries/sim/src/native/g3_commands.cpp"
    "${CMAKE_CURRENT_BINARY_DIR}/native/hg_sim_frame.cpp"
    "${ntr_source}/libraries/sim/src/native/g2_frame.cpp"
    "${ntr_source}/libraries/sim/src/sim_g2.cpp"
    "${ntr_source}/libraries/sim/src/sim_audio.cpp"
    "${ntr_source}/libraries/sim/src/blip-buf/blip_buf.c"
    hardware_drivers/audio/native_audio.cpp
    "${ntr_source}/libraries/sim7/src/snd/snd_channel.c"
    # Preserve the command processor ABI and original strip assembly.
    "${ntr_source}/libraries/sim/src/sim_g3_CommandProcessor.cpp"
    "${PROJECT_SOURCE_DIR}/hardware_drivers/firmware/pxi.c"
    hardware_drivers/firmware/nvram.c)
target_sources(ntr_sim_state PRIVATE hardware_drivers/wireless/native_wireless.c)
# Original ARM7 sound sequencer, reused by the native PXI service.
# Preserve SSEQ execution rather than substituting sound-command stubs.
target_sources(ntr_sim_state PRIVATE
    "${ntr_source}/libraries/sim7/src/snd/snd_seq.c")

target_sources(ntr_sim_state PRIVATE
    "${ntr_source}/libraries/sim7/src/snd/snd_exchannel.c")
target_sources(ntr_sim_state PRIVATE
    "${PROJECT_SOURCE_DIR}/hardware_drivers/audio/sim_sound_state.cpp")
# The host compositor must meet the DS frame period; keep ordinary IEEE math.
set_source_files_properties("${ntr_source}/libraries/sim/src/native/g2_frame.cpp"
    PROPERTIES COMPILE_OPTIONS "-O2")
target_compile_features(ntr_sim_state PRIVATE cxx_std_17)
target_include_directories(ntr_sim_state PRIVATE "${ntr_source}/libraries/sim7/include")
target_include_directories(ntr_sim_state PRIVATE "${ntr_source}/libraries/sim/include")
target_link_libraries(ntr_sim_state PUBLIC hg_g3_metal hg_desktop)
target_link_libraries(nitro_sdk INTERFACE ntr_sim_state)
target_link_options(nitro_sdk INTERFACE -Wl,-dead_strip)

# --- 8. SDK correctness tests ------------------------------------------------
enable_testing()
add_executable(test_native_g2 tests/test_native_g2.cpp)
target_link_libraries(test_native_g2 PRIVATE nitro_sdk)
target_compile_options(test_native_g2 PRIVATE -UNDEBUG)
add_test(NAME native_g2 COMMAND test_native_g2)
add_executable(test_native_mixer tests/test_native_mixer.cpp)
target_link_libraries(test_native_mixer PRIVATE nitro_sdk)
target_compile_options(test_native_mixer PRIVATE -UNDEBUG)
add_test(NAME native_mixer COMMAND test_native_mixer)
add_executable(test_native_desktop tests/test_native_desktop.mm)
target_compile_options(test_native_desktop PRIVATE -fobjc-arc -UNDEBUG)
target_link_libraries(test_native_desktop PRIVATE hg_desktop)
add_test(NAME native_desktop COMMAND test_native_desktop)
set_tests_properties(native_desktop PROPERTIES TIMEOUT 20 RUN_SERIAL TRUE)
add_executable(test_native_nvram_compact tests/test_native_nvram_compact.c hardware_drivers/firmware/nvram.c)
target_compile_definitions(test_native_nvram_compact PRIVATE HG_NVRAM_UNIT_TEST)
target_include_directories(test_native_nvram_compact PRIVATE "${PROJECT_SOURCE_DIR}/tests" "${PROJECT_SOURCE_DIR}/hardware_drivers/firmware")
target_compile_options(test_native_nvram_compact PRIVATE -UNDEBUG)
add_test(NAME native_nvram_compact COMMAND test_native_nvram_compact)

add_executable(test_native_cartridge_storage tests/test_native_cartridge_storage.c)
add_executable(test_native_backup tests/test_native_backup.c)
target_link_libraries(test_native_backup PRIVATE nitro_sdk)
target_compile_options(test_native_backup PRIVATE -UNDEBUG)
add_test(NAME native_backup COMMAND test_native_backup "${PROJECT_BINARY_DIR}")
set_tests_properties(native_backup PROPERTIES TIMEOUT 20)
target_link_libraries(test_native_cartridge_storage PRIVATE native_host)
add_test(NAME native_cartridge_storage
    COMMAND test_native_cartridge_storage "${PROJECT_BINARY_DIR}")
add_executable(test_metal_raster tests/test_metal_raster.c)
target_link_libraries(test_metal_raster PRIVATE hg_metal_raster)
set_target_properties(test_metal_raster PROPERTIES LINKER_LANGUAGE OBJCXX)
target_compile_options(test_metal_raster PRIVATE -UNDEBUG)
add_test(NAME real_metal_raster COMMAND test_metal_raster)
add_executable(test_sdk_interfaces tests/test_sdk_interfaces.c)
target_link_libraries(test_sdk_interfaces PRIVATE nitro_sdk)
target_compile_options(test_sdk_interfaces PRIVATE -UNDEBUG)
add_test(NAME sdk_interfaces COMMAND test_sdk_interfaces)
add_executable(test_qsort tests/test_qsort.c)
target_link_libraries(test_qsort PRIVATE ntr_math)
target_compile_options(test_qsort PRIVATE -UNDEBUG)
add_test(NAME native_qsort COMMAND test_qsort)
find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
include("${PROJECT_SOURCE_DIR}/cmake/native_wvr_arm7.cmake")
option(HEARTGOLD_TRACE_BUILD "Record individual Make rule wall intervals" OFF)
add_test(NAME build_trace_observation COMMAND "${Python3_EXECUTABLE}" -B
    "${PROJECT_SOURCE_DIR}/tests/test_build_trace.py" --build "${PROJECT_BINARY_DIR}/trace-tests")
if(HEARTGOLD_TRACE_BUILD)
    foreach(kind COMPILE LINK CUSTOM)
        string(TOLOWER "${kind}" trace_kind)
        set_property(GLOBAL PROPERTY RULE_LAUNCH_${kind}
            "\"${Python3_EXECUTABLE}\" -B \"${PROJECT_SOURCE_DIR}/cmake/trace_build.py\" ${trace_kind}")
    endforeach()
endif()
add_test(NAME native_qsort_adaptations COMMAND "${Python3_EXECUTABLE}" -B
    "${PROJECT_SOURCE_DIR}/tests/test_native_qsort.py")
add_executable(test_os tests/test_os.c)
target_link_libraries(test_os PRIVATE nitro_sdk)
add_test(NAME os_init COMMAND test_os)
set_tests_properties(os_init PROPERTIES TIMEOUT 10)
add_executable(test_host tests/test_host.c)
target_link_libraries(test_host PRIVATE native_host)
add_test(NAME native_host COMMAND test_host)
set_tests_properties(native_host PROPERTIES TIMEOUT 10)
add_executable(test_heap tests/test_heap.c
    "${game_source}/lib/NitroSystem/src/fnd_expheap.c"
    "${game_source}/lib/NitroSystem/src/fnd_heapcommon.c"
    "${game_source}/lib/NitroSystem/src/fnd_list.c")
target_link_libraries(test_heap PRIVATE nitro_sdk)
target_compile_options(test_heap PRIVATE "-idirafter${game_source}/lib/include"
    -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_heap PRIVATE -fsanitize=address,undefined)
add_dependencies(test_heap fx_constants)
add_test(NAME nitrosystem_heap COMMAND test_heap)
# The game build selects the guarded native heap adaptation for this test.
set_tests_properties(nitrosystem_heap PROPERTIES TIMEOUT 30)
add_executable(uncompress_reference "${game_source}/tools/asmdiff/ntruncompbw.c")
add_executable(test_uncompress tests/test_uncompress.c hardware_drivers/os/mi.c)
target_link_libraries(test_uncompress PRIVATE nitro_sdk)
target_compile_options(test_uncompress PRIVATE -O2 -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_uncompress PRIVATE -fsanitize=address,undefined)
add_dependencies(test_uncompress fx_constants)
add_test(NAME backward_decompression COMMAND test_uncompress $<TARGET_FILE:uncompress_reference>)
set_tests_properties(backward_decompression PROPERTIES TIMEOUT 20 ENVIRONMENT "ASAN_OPTIONS=detect_leaks=0")


# A game build always includes the complete source-owned image graph.
option(HEARTGOLD_NATIVE_OVERLAYS "Build the original native overlay integration" ON)

# --- 9. Original HeartGold (default), with its native build adaptations --------
function(heartgold_test_fixture fixture)
    set_property(GLOBAL APPEND PROPERTY HG_TEST_FIXTURE_NAMES "${fixture}")
    set_property(GLOBAL APPEND PROPERTY HG_TEST_FIXTURE_TARGETS ${ARGN})
endfunction()

option(HEARTGOLD_BUILD_GAME "Build original HeartGold and its assets" ON)
if(HEARTGOLD_BUILD_GAME)
    if(NOT CMAKE_GENERATOR STREQUAL "Ninja")
        message(FATAL_ERROR "The production game requires Ninja. Use a fresh Ninja build directory.")
    endif()
    if(NOT HEARTGOLD_NATIVE_OVERLAYS)
        message(FATAL_ERROR "heartgold requires the complete native image graph; HEARTGOLD_NATIVE_OVERLAYS must be ON")
    endif()
    find_package(Python3 3.9 REQUIRED COMPONENTS Interpreter)
    include("${CMAKE_CURRENT_LIST_DIR}/cmake/heartgold.cmake")
    set(HEARTGOLD_GUEST32_LLVM_DIR "" CACHE PATH "LLVM 23 configuration required by the production game build")
    if(NOT HEARTGOLD_GUEST32_LLVM_DIR)
        find_program(hg_llvm_config NAMES llvm-config)
        if(NOT hg_llvm_config)
            find_program(hg_brew NAMES brew)
            if(hg_brew)
                execute_process(COMMAND "${hg_brew}" --prefix llvm
                    OUTPUT_VARIABLE hg_llvm_prefix OUTPUT_STRIP_TRAILING_WHITESPACE
                    RESULT_VARIABLE hg_llvm_missing ERROR_QUIET)
                if(NOT hg_llvm_missing)
                    find_program(hg_llvm_config NAMES llvm-config HINTS "${hg_llvm_prefix}/bin")
                endif()
            endif()
        endif()
        if(NOT hg_llvm_config)
            message(FATAL_ERROR "The production game requires LLVM 23. Run ./build.sh to install its build dependencies.")
        endif()
        execute_process(COMMAND "${hg_llvm_config}" --cmakedir
            OUTPUT_VARIABLE hg_llvm_cmake OUTPUT_STRIP_TRAILING_WHITESPACE
            COMMAND_ERROR_IS_FATAL ANY)
        set(HEARTGOLD_GUEST32_LLVM_DIR "${hg_llvm_cmake}" CACHE PATH
            "LLVM 23 configuration required by the production game build" FORCE)
    endif()
    include("${CMAKE_CURRENT_LIST_DIR}/cmake/guest32.cmake")
    include("${CMAKE_CURRENT_LIST_DIR}/cmake/native_overlays.cmake")
    include("${CMAKE_CURRENT_LIST_DIR}/cmake/native_nnsys_tables.cmake")
    include("${CMAKE_CURRENT_LIST_DIR}/cmake/semantic_slots.cmake")
endif()

# Geometry arithmetic is independently sanitizer-tested without the renderer.
add_executable(test_g3_native_math tests/test_g3_native_math.c
    "${ntr_source}/libraries/sim/src/native/g3_math.c")
target_include_directories(test_g3_native_math PRIVATE "${ntr_source}/include")
target_compile_options(test_g3_native_math PRIVATE -UNDEBUG -fsanitize=address,undefined -fno-sanitize-recover=all)
target_link_options(test_g3_native_math PRIVATE -fsanitize=address,undefined)
add_test(NAME native_g3_math COMMAND test_g3_native_math)
add_executable(test_g3_native tests/test_g3_native.cpp)
target_link_libraries(test_g3_native PRIVATE nitro_sdk)
target_compile_options(test_g3_native PRIVATE -UNDEBUG)
add_test(NAME native_g3_commands_metal COMMAND test_g3_native)
set_tests_properties(native_g3_commands_metal PROPERTIES TIMEOUT 30)


# Native fixtures launch Clang directly; inherit the build's SDK without
# replacing test-specific environments. Guest32 subdirectory tests stay separate.
if(APPLE)
    set(hg_test_sdk "${CMAKE_OSX_SYSROOT}")
    if(NOT hg_test_sdk)
        set(hg_test_sdk "${CMAKE_C_COMPILER_APPLE_SYSROOT}")
    endif()
    if(NOT IS_DIRECTORY "${hg_test_sdk}")
        if(NOT hg_test_sdk)
            set(hg_test_sdk macosx)
        endif()
        execute_process(COMMAND xcrun --sdk "${hg_test_sdk}" --show-sdk-path
            OUTPUT_VARIABLE hg_test_sdk OUTPUT_STRIP_TRAILING_WHITESPACE
            COMMAND_ERROR_IS_FATAL ANY)
    endif()
    if(NOT IS_DIRECTORY "${hg_test_sdk}")
        message(FATAL_ERROR "Native tests require the configured macOS SDK: ${hg_test_sdk}")
    endif()
    file(REAL_PATH "${hg_test_sdk}" hg_test_sdk)
    # Independent Make invocations must not regenerate or mutate this same
    # production binary directory concurrently. Isolated fixture builds and
    # read-only checks remain parallel.
    get_property(hg_fixture_names GLOBAL PROPERTY HG_TEST_FIXTURE_NAMES)
    get_property(hg_fixture_targets GLOBAL PROPERTY HG_TEST_FIXTURE_TARGETS)
    list(REMOVE_DUPLICATES hg_fixture_names)
    list(REMOVE_DUPLICATES hg_fixture_targets)
    if(hg_fixture_targets)
        # Build test fixtures in the main Ninja graph, concurrently with the
        # application. CTest's fixture setup becomes an up-to-date check,
        # rather than a second, serialized compilation phase.
        add_custom_target(heartgold_test_fixtures ALL DEPENDS ${hg_fixture_targets})
        add_test(NAME native_test_fixtures_build COMMAND "${CMAKE_COMMAND}" --build
            "${PROJECT_BINARY_DIR}" --target heartgold_test_fixtures -j8)
        set_tests_properties(native_test_fixtures_build PROPERTIES FIXTURES_SETUP "${hg_fixture_names}")
    endif()
    foreach(hg_build_test IN ITEMS native_test_fixtures_build dwc_typed_data guest32_execution_boundary
            global_terminal_native_images global_terminal_native_image40)
        if(TEST ${hg_build_test})
            set_property(TEST ${hg_build_test} APPEND PROPERTY RESOURCE_LOCK production_binary_tree)
        endif()
    endforeach()
    get_property(hg_native_tests DIRECTORY PROPERTY TESTS)
    set_property(TEST ${hg_native_tests} APPEND PROPERTY ENVIRONMENT "SDKROOT=${hg_test_sdk}")
endif()
