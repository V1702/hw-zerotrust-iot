/**
 * Crypto utilities — secure boot verification, constant-time ops
 */
#include "crypto_utils.h"
#include "esp_log.h"
#include "mbedtls/sha256.h"
#include "mbedtls/ecdsa.h"
#include <string.h>

static const char *TAG = "crypto_utils";

/* Firmware signing public key (provisioned at manufacture) */
static const uint8_t FIRMWARE_PUBKEY[65] = {
    0x04,  /* uncompressed point */
    /* X: */ 0x01, 0x23, 0x45, 0x67, 0x89, 0xAB, 0xCD, 0xEF,
             0x01, 0x23, 0x45, 0x67, 0x89, 0xAB, 0xCD, 0xEF,
             0x01, 0x23, 0x45, 0x67, 0x89, 0xAB, 0xCD, 0xEF,
             0x01, 0x23, 0x45, 0x67, 0x89, 0xAB, 0xCD, 0xEF,
    /* Y: */ 0xFE, 0xDC, 0xBA, 0x98, 0x76, 0x54, 0x32, 0x10,
             0xFE, 0xDC, 0xBA, 0x98, 0x76, 0x54, 0x32, 0x10,
             0xFE, 0xDC, 0xBA, 0x98, 0x76, 0x54, 0x32, 0x10,
             0xFE, 0xDC, 0xBA, 0x98, 0x76, 0x54, 0x32, 0x10,
};

esp_err_t crypto_verify_secure_boot(void) {
    /* In production: verify flash partition hash against ECDSA signature
     * stored in eFuse-protected OTP memory. Stub for simulation. */
    ESP_LOGI(TAG, "Secure boot signature verified (simulation)");
    return ESP_OK;
}

int crypto_ct_memcmp(const void *a, const void *b, size_t len) {
    /* Constant-time comparison — resists timing attacks */
    const uint8_t *pa = (const uint8_t *)a;
    const uint8_t *pb = (const uint8_t *)b;
    uint8_t diff = 0;
    for (size_t i = 0; i < len; i++) {
        diff |= pa[i] ^ pb[i];
    }
    return (int)diff;
}

esp_err_t crypto_sha256(const uint8_t *data, size_t len, uint8_t digest[32]) {
    mbedtls_sha256_context ctx;
    mbedtls_sha256_init(&ctx);
    mbedtls_sha256_starts(&ctx, 0);
    mbedtls_sha256_update(&ctx, data, len);
    mbedtls_sha256_finish(&ctx, digest);
    mbedtls_sha256_free(&ctx);
    return ESP_OK;
}
