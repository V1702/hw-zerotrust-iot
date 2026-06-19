/**
 * ESP32 Device Agent — Zero-Trust IoT with Side-Channel Defense
 * Entry point: secure boot check → HSM attestation → MQTT connect → main loop
 */
#include <stdio.h>
#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "nvs_flash.h"
#include "hsm_driver.h"
#include "zerotrust_client.h"
#include "crypto_utils.h"

static const char *TAG = "device_agent";

#define DEVICE_ID_MAX 32
#define FIRMWARE_VERSION "1.0.0"

static char g_device_id[DEVICE_ID_MAX];

static void derive_device_id(void) {
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_WIFI_STA);
    snprintf(g_device_id, sizeof(g_device_id),
             "dev_%02x%02x%02x%02x%02x%02x",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
}

static esp_err_t secure_init(void) {
    esp_err_t ret;

    /* Verify secure boot signature before any other init */
    ret = crypto_verify_secure_boot();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Secure boot verification FAILED — halting");
        esp_restart();
    }

    /* Initialize HSM (ATECC608A) */
    ret = hsm_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "HSM init failed: %d", ret);
        return ret;
    }

    /* Perform device attestation */
    uint8_t attest_cert[512];
    size_t cert_len = sizeof(attest_cert);
    ret = hsm_get_attestation_cert(attest_cert, &cert_len);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "HSM attestation failed: %d", ret);
        return ret;
    }

    ESP_LOGI(TAG, "Secure init complete. Device: %s FW: %s", g_device_id, FIRMWARE_VERSION);
    return ESP_OK;
}

static void main_task(void *pvParam) {
    esp_err_t ret;

    /* Authenticate with zero-trust gateway */
    zt_auth_result_t auth = {0};
    ret = zt_authenticate(g_device_id, &auth);
    if (ret != ESP_OK || auth.trust_level < ZT_TRUST_ATTESTED) {
        ESP_LOGE(TAG, "Zero-trust auth failed — entering standby");
        vTaskDelay(pdMS_TO_TICKS(60000));
        esp_restart();
    }

    ESP_LOGI(TAG, "Authenticated. Trust: %d Session: %.8s...", auth.trust_level, auth.session_token);

    /* Main telemetry + crypto loop */
    while (1) {
        /* Perform AES operation (observed by power monitor) */
        uint8_t plaintext[16] = {0};
        uint8_t ciphertext[16] = {0};
        hsm_aes_encrypt(HSM_SLOT_SESSION, plaintext, ciphertext);

        /* Send telemetry over authenticated MQTT */
        zt_send_telemetry(g_device_id, auth.session_token, ciphertext, 16);

        vTaskDelay(pdMS_TO_TICKS(1000));
    }
}

void app_main(void) {
    ESP_ERROR_CHECK(nvs_flash_init());
    derive_device_id();
    ESP_ERROR_CHECK(secure_init());
    xTaskCreate(main_task, "main_task", 8192, NULL, 5, NULL);
}
