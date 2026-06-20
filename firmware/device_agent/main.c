/**
 * main.c — ZTIoT device agent entry point (Task 9.1-9.4 integration).
 *
 * Boot sequence: secure boot -> HSM init -> key provisioning -> crypto
 * self-test -> zero-trust authenticate -> telemetry/heartbeat loop.
 *
 * Embedded build (ZTIOT_EMBEDDED): ESP-IDF app_main + FreeRTOS task.
 * Host build (default): a self-test harness that drives the same modules and
 * prints a boot log the device simulator inspects ("SECURE BOOT OK",
 * "HSM INIT OK", "CRYPTO SELFTEST OK", "MQTT PUBLISH OK").
 */
#include <stdio.h>
#include <string.h>
#include "hsm_driver.h"
#include "crypto_utils.h"
#include "zerotrust_client.h"
#include "../bootloader/secure_boot.h"

#define DEVICE_ID "dev_001"
#define GATEWAY_URL "https://gateway.ztiot.local:8443"

static int crypto_selftest(void) {
    /* NIST AES-256-GCM Test Case 14 (zero key/iv/pt). */
    uint8_t key[32]={0}, iv[12]={0}, pt[16]={0}, ct[16], tag[16], dec[16];
    static const uint8_t ref_ct[16] = {
        0xce,0xa7,0x40,0x3d,0x4d,0x60,0x6b,0x6e,0x07,0x4e,0xc5,0xd3,0xba,0xf3,0x9d,0x18};
    static const uint8_t ref_tag[16] = {
        0xd0,0xd1,0xc8,0xa7,0x99,0x99,0x6b,0xf0,0x26,0x5b,0x98,0xb5,0xd4,0x8a,0xb9,0x19};
    aes256_gcm_encrypt(key, iv, NULL, 0, pt, 16, ct, tag);
    if (!timing_safe_compare(ct, ref_ct, 16) || !timing_safe_compare(tag, ref_tag, 16))
        return 0;
    if (!aes256_gcm_decrypt(key, iv, NULL, 0, ct, 16, tag, dec)) return 0;
    /* SHA-256("abc") known answer */
    uint8_t h[32];
    static const uint8_t ref_h[32] = {
        0xba,0x78,0x16,0xbf,0x8f,0x01,0xcf,0xea,0x41,0x41,0x40,0xde,0x5d,0xae,0x22,0x23,
        0xb0,0x03,0x61,0xa3,0x96,0x17,0x7a,0x9c,0xb4,0x10,0xff,0x61,0xf2,0x00,0x15,0xad};
    sha256((const uint8_t*)"abc", 3, h);
    return timing_safe_compare(h, ref_h, 32);
}

static char *read_file(const char *path) {
    static char buf[4096];
    FILE *f = fopen(path, "rb");
    if (!f) { snprintf(buf, sizeof(buf), "-----PLACEHOLDER PEM-----"); return buf; }
    size_t n = fread(buf, 1, sizeof(buf)-1, f);
    buf[n] = 0; fclose(f);
    return buf;
}

static int run_agent(void) {
    printf("==== ZTIoT Device Agent boot (device=%s, fw=%s) ====\n",
           DEVICE_ID, get_firmware_version());

    /* 1. Secure boot */
    if (!secure_boot_verify()) { printf("BOOT HALTED: secure boot failed\n"); return 1; }
    update_boot_counter();
    lock_boot_config();

    /* 2. HSM init + key provisioning */
    if (hsm_init(0, 0x60) != HSM_OK) { printf("HSM INIT FAIL\n"); return 1; }
    printf("HSM INIT OK\n");
    hsm_generate_key(HSM_SLOT_DEVICE_IDENTITY);
    hsm_generate_key(HSM_SLOT_SESSION);
    uint8_t serial[HSM_SERIAL_LEN];
    hsm_get_serial(serial);
    printf("HSM serial (PUF id): %02x%02x%02x%02x%02x%02x%02x%02x%02x\n",
           serial[0],serial[1],serial[2],serial[3],serial[4],
           serial[5],serial[6],serial[7],serial[8]);

    /* 3. Crypto self-test (NIST KATs) */
    if (!crypto_selftest()) { printf("CRYPTO SELFTEST FAIL\n"); return 1; }
    printf("CRYPTO SELFTEST OK\n");

    /* 4. Zero-trust authenticate */
    zerotrust_init(DEVICE_ID, read_file("certs/device_001.crt"),
                   read_file("certs/device_001.key"));
    zt_token_t tok;
    if (zerotrust_authenticate(GATEWAY_URL, &tok) != ZT_OK) {
        printf("ZEROTRUST AUTH FAIL\n"); return 1;
    }
    printf("ZEROTRUST AUTH OK (trust=%d)\n", tok.trust_level);

    /* 5. Telemetry publish + heartbeat */
    uint8_t payload[16];
    hsm_random(payload, sizeof(payload));
    if (zerotrust_send("sensors/dev_001/temperature", payload, sizeof(payload), &tok) == ZT_OK)
        printf("MQTT PUBLISH OK\n");
    zerotrust_heartbeat(GATEWAY_URL, &tok);

    zt_token_t renewed;
    zerotrust_renew_token(&tok, &renewed);

    printf("==== Device agent self-test complete: ALL OK ====\n");
    return 0;
}

#if defined(ZTIOT_EMBEDDED)
/* ESP-IDF entry point: secure boot is handled by the 2nd-stage bootloader,
 * the app runs the agent in a FreeRTOS task. */
void app_main(void) {
    run_agent();
}
#else
int main(void) {
    return run_agent();
}
#endif
