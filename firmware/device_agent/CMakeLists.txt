cmake_minimum_required(VERSION 3.16)
set(COMPONENT_SRCS
    "main.c"
    "hsm_driver.c"
    "zerotrust_client.c"
    "crypto_utils.c"
)
set(COMPONENT_ADD_INCLUDEDIRS ".")
register_component()
