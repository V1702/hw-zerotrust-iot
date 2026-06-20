/**
 * hsm_driver.c — ATECC608A secure-element driver (Task 9.2).
 *
 * Build modes:
 *   ZTIOT_EMBEDDED : real ATECC608A over I2C via cryptoauthlib (ESP32/ARM).
 *   (default/host) : software secure element with in-RAM slots, a SHA-256
 *                    DRBG and HMAC-based slot signing — lets the agent run and
 *                    be tested on a desktop. HOST signing is an HMAC stand-in
 *                    for the chip's ECDSA-P256; clearly marked as simulation.
 */
#include "hsm_driver.h"
#include "crypto_utils.h"
#include <string.h>
#include <stdio.h>

#if defined(ZTIOT_EMBEDDED)
#include "cryptoauthlib.h"   /* provided by ESP-IDF / vendor component */
#endif

/* ---- software secure element state (host simulation) ---------------- */
typedef struct {
    uint8_t key[HSM_KEY_LEN];
    uint8_t in_use;
} hsm_slot_t;

static hsm_slot_t g_slots[HSM_NUM_SLOTS];
static uint8_t g_serial[HSM_SERIAL_LEN];
static uint8_t g_drbg_state[32];
static int g_initialised = 0;

/* SHA-256 based DRBG (simulation TRNG). The real driver uses the ATECC608A
 * hardware RNG; this is a deterministic-seeded stand-in for host testing. */
static void drbg_reseed(uint32_t extra) {
    uint8_t seed[64];
    uintptr_t a = (uintptr_t)&seed;     /* stack-address entropy */
    static uint32_t ctr = 0x9E3779B9u;
    ctr = ctr * 1664525u + 1013904223u + extra;
    memset(seed, 0, sizeof(seed));
    memcpy(seed, &a, sizeof(a));
    memcpy(seed + 8, &ctr, sizeof(ctr));
    memcpy(seed + 16, g_drbg_state, 32);
    sha256(seed, sizeof(seed), g_drbg_state);
}

static void drbg_bytes(uint8_t *out, size_t len) {
    uint8_t block[32];
    size_t off = 0;
    uint32_t c = 0;
    while (off < len) {
        uint8_t in[36];
        memcpy(in, g_drbg_state, 32);
        in[32]=(uint8_t)(c>>24); in[33]=(uint8_t)(c>>16);
        in[34]=(uint8_t)(c>>8);  in[35]=(uint8_t)c;
        sha256(in, sizeof(in), block);
        size_t n = (len - off) < 32 ? (len - off) : 32;
        memcpy(out + off, block, n);
        off += n; c++;
    }
    drbg_reseed(c);
}

int hsm_init(int i2c_port, uint8_t i2c_addr) {
#if defined(ZTIOT_EMBEDDED)
    ATCAIfaceCfg cfg = cfg_ateccx08a_i2c_default;
    cfg.atcai2c.address = i2c_addr;
    cfg.atcai2c.bus = (uint8_t)i2c_port;
    if (atcab_init(&cfg) != ATCA_SUCCESS) return HSM_ERR;
    if (atcab_read_serial_number(g_serial) != ATCA_SUCCESS) return HSM_ERR;
#else
    (void)i2c_port;
    memset(g_slots, 0, sizeof(g_slots));
    memset(g_drbg_state, 0, sizeof(g_drbg_state));
    drbg_reseed((uint32_t)i2c_addr);
    /* derive a stable 9-byte serial (PUF/identity fingerprint source) */
    uint8_t h[32];
    const char *tag = "ZTIOT-ATECC608A-SIM-SERIAL";
    sha256((const uint8_t*)tag, strlen(tag), h);
    g_serial[0] = 0x01; g_serial[1] = 0x23;             /* ATECC fixed prefix */
    memcpy(g_serial + 2, h, 6);
    g_serial[8] = 0xEE;                                 /* ATECC fixed suffix */
#endif
    g_initialised = 1;
    printf("[hsm] ATECC608A init OK (port=%d addr=0x%02X)\n", i2c_port, i2c_addr);
    return HSM_OK;
}

int hsm_generate_key(uint8_t key_slot) {
    if (!g_initialised || key_slot >= HSM_NUM_SLOTS) return HSM_ERR;
#if defined(ZTIOT_EMBEDDED)
    uint8_t pub[64];
    if (atcab_genkey(key_slot, pub) != ATCA_SUCCESS) return HSM_ERR;
#else
    drbg_bytes(g_slots[key_slot].key, HSM_KEY_LEN);
    g_slots[key_slot].in_use = 1;
#endif
    printf("[hsm] key provisioned in slot %u\n", key_slot);
    return HSM_OK;
}

int hsm_sign(uint8_t key_slot, const uint8_t *data, size_t data_len,
             uint8_t signature[HSM_SIG_LEN]) {
    if (!g_initialised || key_slot >= HSM_NUM_SLOTS) return HSM_ERR;
#if defined(ZTIOT_EMBEDDED)
    uint8_t digest[32];
    sha256(data, data_len, digest);
    if (atcab_sign(key_slot, digest, signature) != ATCA_SUCCESS) return HSM_ERR;
#else
    if (!g_slots[key_slot].in_use) return HSM_ERR;
    /* HOST-SIM: HMAC stands in for the chip's ECDSA-P256 signature.
     * Two domain-separated HMACs fill the 64-byte signature field. */
    uint8_t d1[32], d2[32];
    hmac_sha256(g_slots[key_slot].key, HSM_KEY_LEN, data, data_len, d1);
    uint8_t dom[1] = { 0x01 };
    uint8_t buf2[64];
    size_t cp = data_len < 63 ? data_len : 63;
    buf2[0] = dom[0];
    memcpy(buf2 + 1, data, cp);
    hmac_sha256(g_slots[key_slot].key, HSM_KEY_LEN, buf2, cp + 1, d2);
    memcpy(signature, d1, 32);
    memcpy(signature + 32, d2, 32);
#endif
    return HSM_OK;
}

int hsm_verify(uint8_t key_slot, const uint8_t *data, size_t data_len,
               const uint8_t signature[HSM_SIG_LEN]) {
    if (!g_initialised || key_slot >= HSM_NUM_SLOTS) return 0;
#if defined(ZTIOT_EMBEDDED)
    uint8_t digest[32], pub[64];
    sha256(data, data_len, digest);
    if (atcab_get_pubkey(key_slot, pub) != ATCA_SUCCESS) return 0;
    bool ok = false;
    if (atcab_verify_extern(digest, signature, pub, &ok) != ATCA_SUCCESS) return 0;
    return ok ? 1 : 0;
#else
    uint8_t expect[HSM_SIG_LEN];
    if (hsm_sign(key_slot, data, data_len, expect) != HSM_OK) return 0;
    return timing_safe_compare(expect, signature, HSM_SIG_LEN);
#endif
}

int hsm_random(uint8_t *buf, size_t len) {
    if (!g_initialised) return HSM_ERR;
#if defined(ZTIOT_EMBEDDED)
    while (len) {
        uint8_t rnd[32];
        if (atcab_random(rnd) != ATCA_SUCCESS) return HSM_ERR;
        size_t n = len < 32 ? len : 32;
        memcpy(buf, rnd, n); buf += n; len -= n;
    }
#else
    drbg_bytes(buf, len);
#endif
    return HSM_OK;
}

int hsm_get_serial(uint8_t serial_buf[HSM_SERIAL_LEN]) {
    if (!g_initialised) return HSM_ERR;
    memcpy(serial_buf, g_serial, HSM_SERIAL_LEN);
    return HSM_OK;
}
