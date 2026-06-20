/**
 * zerotrust_client.h — device-side zero-trust client (Task 9.1).
 *
 * Implements the device end of the gateway protocol: HSM-backed challenge
 * authentication, JWT-authenticated mTLS MQTT publish, token renewal and a
 * periodic heartbeat that re-validates the session. On ESP32 the transport is
 * mbedTLS (TLS 1.3 mutual auth) + MQTT-C; the host build simulates transport
 * while keeping the real crypto/HSM logic.
 */
#ifndef ZTIOT_ZEROTRUST_CLIENT_H
#define ZTIOT_ZEROTRUST_CLIENT_H

#include <stddef.h>
#include <stdint.h>

#define ZT_TOKEN_MAX 256
#define ZT_OK 0
#define ZT_ERR -1

typedef enum {
    ZT_TRUST_UNKNOWN = 0,
    ZT_TRUST_SOFTWARE = 1,
    ZT_TRUST_HARDWARE = 2,
} zt_trust_t;

typedef struct {
    char token[ZT_TOKEN_MAX];   /* JWT-like session token */
    zt_trust_t trust_level;
    uint32_t expires_in;        /* seconds */
} zt_token_t;

/* Initialise the client with its identity + mTLS material. */
int zerotrust_init(const char *device_id, const char *cert_pem, const char *key_pem);

/* Authenticate to the gateway; fills `out` with the issued session token. */
int zerotrust_authenticate(const char *server_url, zt_token_t *out);

/* Publish `payload` to `topic` over mTLS MQTT with the JWT in the auth header. */
int zerotrust_send(const char *topic, const uint8_t *payload, size_t len,
                   const zt_token_t *token);

/* Exchange an expiring token for a fresh one. */
int zerotrust_renew_token(const zt_token_t *old_token, zt_token_t *new_token);

/* 60-second heartbeat: re-validate the session against the gateway. */
int zerotrust_heartbeat(const char *server_url, const zt_token_t *token);

#endif /* ZTIOT_ZEROTRUST_CLIENT_H */
