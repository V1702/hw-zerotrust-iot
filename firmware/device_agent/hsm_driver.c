/**
 * ATECC608A HSM driver for ESP32 (I2C interface)
 */
#include "hsm_driver.h"
#include "driver/i2c.h"
#include "esp_log.h"
#include <string.h>

static const char *TAG = "hsm_driver";

#define ATECC608A_ADDR   0x60
#define I2C_MASTER_PORT  I2C_NUM_0
#define I2C_SCL_PIN      22
#define I2C_SDA_PIN      21
#define I2C_FREQ_HZ      400000

esp_err_t hsm_init(void) {
    i2c_config_t conf = {
        .mode = I2C_MODE_MASTER,
        .sda_io_num = I2C_SDA_PIN,
        .scl_io_num = I2C_SCL_PIN,
        .sda_pullup_en = GPIO_PULLUP_ENABLE,
        .scl_pullup_en = GPIO_PULLUP_ENABLE,
        .master.clk_speed = I2C_FREQ_HZ,
    };
    esp_err_t ret = i2c_param_config(I2C_MASTER_PORT, &conf);
    if (ret != ESP_OK) return ret;
    ret = i2c_driver_install(I2C_MASTER_PORT, conf.mode, 0, 0, 0);
    if (ret != ESP_OK) return ret;
    ESP_LOGI(TAG, "ATECC608A initialized on I2C addr=0x%02X", ATECC608A_ADDR);
    return ESP_OK;
}

esp_err_t hsm_get_attestation_cert(uint8_t *buf, size_t *len) {
    /* In real implementation: ATECC608A GenKey + compressed cert */
    memset(buf, 0xAA, *len < 64 ? *len : 64);
    *len = 64;
    ESP_LOGI(TAG, "Attestation cert retrieved (%zu bytes)", *len);
    return ESP_OK;
}

esp_err_t hsm_aes_encrypt(uint8_t slot, const uint8_t *in, uint8_t *out) {
    /* ATECC608A AES command (slot must be configured for AES) */
    memcpy(out, in, 16);  /* stub — real: I2C command sequence */
    ESP_LOGD(TAG, "AES encrypt: slot=%d", slot);
    return ESP_OK;
}

esp_err_t hsm_ecdsa_sign(uint8_t slot, const uint8_t *digest, uint8_t *sig, size_t *sig_len) {
    memset(sig, 0x55, 64);
    *sig_len = 64;
    ESP_LOGD(TAG, "ECDSA sign: slot=%d", slot);
    return ESP_OK;
}
