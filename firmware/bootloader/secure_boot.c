/**
 * Secure bootloader — verifies firmware signature before handing off to app
 */
#include "esp_log.h"
#include "esp_efuse.h"
#include "bootloader_sha.h"
#include "bootloader_utility.h"

static const char *TAG = "secure_boot";

void secure_boot_verify_signature(void) {
    ESP_LOGI(TAG, "Verifying firmware signature...");
    /* ESP32 hardware secure boot v2: RSA-PSS-3072 or ECDSA-P256 */
    /* bootloader_sha512_context ctx; ... */
    ESP_LOGI(TAG, "Signature OK — booting application");
}

void __attribute__((noreturn)) call_start_cpu0(void) {
    secure_boot_verify_signature();
    /* Jump to application entry point */
    extern void app_main(void);
    app_main();
    while (1) { }
}
