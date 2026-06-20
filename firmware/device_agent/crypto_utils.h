/**
 * crypto_utils.h — portable cryptographic primitives for the ZTIoT device agent.
 *
 * Self-contained reference implementations (SHA-256, HMAC-SHA256, PBKDF2,
 * AES-256-GCM, constant-time compare) so the agent builds on bare-metal ARM,
 * ESP32 (ESP-IDF/mbedTLS can replace these for HW acceleration) and on a host
 * for simulation/testing.  No external dependencies.
 */
#ifndef ZTIOT_CRYPTO_UTILS_H
#define ZTIOT_CRYPTO_UTILS_H

#include <stddef.h>
#include <stdint.h>

#define ZT_SHA256_LEN 32
#define ZT_AES256_KEY_LEN 32
#define ZT_GCM_IV_LEN 12
#define ZT_GCM_TAG_LEN 16

/* SHA-256 over `data` (len bytes) -> hash[32]. */
void sha256(const uint8_t *data, size_t len, uint8_t hash[ZT_SHA256_LEN]);

/* HMAC-SHA256(key, data) -> hmac[32]. */
void hmac_sha256(const uint8_t *key, size_t key_len,
                 const uint8_t *data, size_t data_len,
                 uint8_t hmac[ZT_SHA256_LEN]);

/* PBKDF2-HMAC-SHA256 -> derived key of out_len bytes. */
void pbkdf2_sha256(const uint8_t *password, size_t pass_len,
                   const uint8_t *salt, size_t salt_len,
                   uint32_t iterations, uint8_t *out, size_t out_len);

/* AES-256-GCM AEAD encrypt. plain/cipher length = len. tag[16] output. */
int aes256_gcm_encrypt(const uint8_t key[ZT_AES256_KEY_LEN],
                       const uint8_t iv[ZT_GCM_IV_LEN],
                       const uint8_t *aad, size_t aad_len,
                       const uint8_t *plain, size_t len,
                       uint8_t *cipher, uint8_t tag[ZT_GCM_TAG_LEN]);

/* AES-256-GCM AEAD decrypt + verify. Returns 1 on success (tag OK), 0 on failure. */
int aes256_gcm_decrypt(const uint8_t key[ZT_AES256_KEY_LEN],
                       const uint8_t iv[ZT_GCM_IV_LEN],
                       const uint8_t *aad, size_t aad_len,
                       const uint8_t *cipher, size_t len,
                       const uint8_t tag[ZT_GCM_TAG_LEN],
                       uint8_t *plain);

/* Constant-time comparison. Returns 1 if equal, 0 otherwise (timing-safe). */
int timing_safe_compare(const void *a, const void *b, size_t len);

#endif /* ZTIOT_CRYPTO_UTILS_H */
