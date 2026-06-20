/**
 * hsm_driver.h — ATECC608A secure-element driver interface (Task 9.2).
 *
 * On ESP32/ARM this talks to a Microchip ATECC608A over I2C (cryptoauthlib).
 * For host simulation a software secure-element with in-RAM key slots is used,
 * so the agent can be exercised end-to-end without the physical chip.
 */
#ifndef ZTIOT_HSM_DRIVER_H
#define ZTIOT_HSM_DRIVER_H

#include <stddef.h>
#include <stdint.h>

#define HSM_OK 0
#define HSM_ERR -1
#define HSM_NUM_SLOTS 16
#define HSM_KEY_LEN 32
#define HSM_SIG_LEN 64
#define HSM_SERIAL_LEN 9     /* ATECC608A serial number is 9 bytes */

#define HSM_SLOT_DEVICE_IDENTITY 0
#define HSM_SLOT_SESSION 1
#define HSM_SLOT_ATTEST 2

/* Initialise the secure element on the given I2C port/address. */
int hsm_init(int i2c_port, uint8_t i2c_addr);

/* Provision a fresh private key in a slot (returns HSM_OK on success). */
int hsm_generate_key(uint8_t key_slot);

/* Sign `data` with the slot's private key. signature buffer must be >= 64 bytes. */
int hsm_sign(uint8_t key_slot, const uint8_t *data, size_t data_len,
             uint8_t signature[HSM_SIG_LEN]);

/* Verify a signature over `data` using the slot key. Returns 1 if valid, else 0. */
int hsm_verify(uint8_t key_slot, const uint8_t *data, size_t data_len,
               const uint8_t signature[HSM_SIG_LEN]);

/* Fill `buf` with `len` cryptographically-random bytes from the SE TRNG. */
int hsm_random(uint8_t *buf, size_t len);

/* Read the 9-byte device serial (root PUF/identity fingerprint source). */
int hsm_get_serial(uint8_t serial_buf[HSM_SERIAL_LEN]);

#endif /* ZTIOT_HSM_DRIVER_H */
