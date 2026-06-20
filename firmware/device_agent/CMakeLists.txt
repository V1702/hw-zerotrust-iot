# CMakeLists.txt — ZTIoT device agent (Task 9.5)
#
# Two build targets:
#   * Host simulation (default): a desktop executable for testing the agent
#     modules with the portable crypto + software secure element.
#   * Embedded (ESP-IDF / ARM bare-metal): set -DZTIOT_EMBEDDED=ON; link
#     mbedTLS (TLS 1.3), MQTT-C, and Microchip cryptoauthlib (ATECC608A).
cmake_minimum_required(VERSION 3.20)
project(ztiot_device_agent C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

option(ZTIOT_EMBEDDED "Build for ESP32/ARM with HW crypto + mbedTLS + MQTT-C" OFF)

set(AGENT_SOURCES
    main.c
    hsm_driver.c
    zerotrust_client.c
    crypto_utils.c
    ${CMAKE_CURRENT_SOURCE_DIR}/../bootloader/secure_boot.c
)

add_executable(zerotrust_agent ${AGENT_SOURCES})
target_include_directories(zerotrust_agent PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}
    ${CMAKE_CURRENT_SOURCE_DIR}/../bootloader
)

if(ZTIOT_EMBEDDED)
    target_compile_definitions(zerotrust_agent PRIVATE ZTIOT_EMBEDDED=1)
    # Provided by the ESP-IDF / vendor SDK build environment:
    #   find_package(mbedtls REQUIRED) ; target_link_libraries(... mbedtls)
    #   target_link_libraries(zerotrust_agent mqttc cryptoauthlib)
endif()

# Produce the flashable image artefact expected by the verifier / simulator.
set_target_properties(zerotrust_agent PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/../build")
add_custom_command(TARGET zerotrust_agent POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E copy
            $<TARGET_FILE:zerotrust_agent>
            "${CMAKE_CURRENT_SOURCE_DIR}/../build/device_agent.bin"
    COMMENT "Staging device_agent.bin")
