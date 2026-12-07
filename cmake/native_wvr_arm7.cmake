# Original ARM7 loader and native hardware transport.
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
add_test(NAME local_plaza_launcher COMMAND "${Python3_EXECUTABLE}" -B
    "${PROJECT_SOURCE_DIR}/tests/test_local_plaza_launcher.py")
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
foreach(original_test IN ITEMS rx beacon)
    add_test(NAME wireless_original_${original_test} COMMAND "${Python3_EXECUTABLE}" -B
        "${PROJECT_SOURCE_DIR}/tests/wireless/test_original_${original_test}.py")
    set_tests_properties(wireless_original_${original_test} PROPERTIES
        WORKING_DIRECTORY "${PROJECT_SOURCE_DIR}" TIMEOUT 60)
endforeach()
