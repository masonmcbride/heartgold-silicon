# Original ARM7 loader, with a native-width PXI boundary and typed BSS.
# Replace only the native SDK's zero-ID/no-op stubs; keep the original ARM
# implementation and all other spinlock behavior in the generated source.
set(_spinlock_original "${ntr_source}/libraries/os/src/os_spinLock.c")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_spinlock_original}")
file(READ "${_spinlock_original}" _spinlock_text)
set(_spinlock_stub [=[s32 OS_GetLockID( void )
{
    return 0;
}

void OS_ReleaseLockID( u16 lockID )
{
    return;
}]=])
string(FIND "${_spinlock_text}" "${_spinlock_stub}" _spinlock_found)
if(_spinlock_found LESS 0)
    message(FATAL_ERROR "Review changed native SDK lock-ID stubs")
endif()
string(REPLACE "${_spinlock_stub}" "#include \"${PROJECT_SOURCE_DIR}/hardware_drivers/os/native_lock_ids.inc\""
    _spinlock_text "${_spinlock_text}")
file(MAKE_DIRECTORY "${PROJECT_BINARY_DIR}/native")
file(CONFIGURE OUTPUT "${PROJECT_BINARY_DIR}/native/os_spinLock.c" CONTENT "${_spinlock_text}" @ONLY)
get_target_property(_os_sources ntr_os SOURCES)
list(REMOVE_ITEM _os_sources "${_spinlock_original}")
set_property(TARGET ntr_os PROPERTY SOURCES ${_os_sources} "${PROJECT_BINARY_DIR}/native/os_spinLock.c")
set(wvr_arm7_source "${PROJECT_BINARY_DIR}/native/wvr-arm7/wvr_arm7.c")
add_custom_command(OUTPUT "${wvr_arm7_source}"
    BYPRODUCTS "${PROJECT_BINARY_DIR}/native/wvr-arm7/wmsp_internal.h"
        "${PROJECT_BINARY_DIR}/native/wvr-arm7/wl_init_layout.h"
    COMMAND "${Python3_EXECUTABLE}" -B "${PROJECT_SOURCE_DIR}/cmake/native_wvr_arm7.py"
        "${game_source}/sub/lib/src/wvr_driver.c" "${wvr_arm7_source}"
    DEPENDS "${PROJECT_SOURCE_DIR}/cmake/native_wvr_arm7.py"
        "${game_source}/sub/lib/src/wvr_driver.c"
        "${game_source}/sub/include/wmsp_internal.h"
        "${game_source}/sub/include/wl_internal.h"
    VERBATIM)
target_sources(ntr_sim_state PRIVATE "${wvr_arm7_source}")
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
set_tests_properties(native_http PROPERTIES TIMEOUT 20)
