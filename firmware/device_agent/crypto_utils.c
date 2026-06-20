/**
 * crypto_utils.c — portable reference crypto for the ZTIoT device agent (Task 9.3).
 *
 * Self-contained, dependency-free implementations of SHA-256, HMAC-SHA256,
 * PBKDF2-HMAC-SHA256, AES-256-GCM and a constant-time compare.  On ESP32 these
 * can be swapped for mbedTLS / hardware crypto; the portable versions guarantee
 * the agent builds and is testable on a host (validated against NIST vectors).
 */
#include "crypto_utils.h"
#include <string.h>

/* ===================================================================== */
/* SHA-256                                                               */
/* ===================================================================== */
typedef struct { uint32_t s[8]; uint64_t len; uint8_t buf[64]; size_t n; } sha256_ctx;

static uint32_t rotr(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }

static const uint32_t K256[64] = {
0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};

static void sha256_init(sha256_ctx *c) {
    static const uint32_t iv[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
                                   0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    memcpy(c->s, iv, sizeof(iv)); c->len = 0; c->n = 0;
}

static void sha256_block(sha256_ctx *c, const uint8_t *p) {
    uint32_t w[64], a,b,d,e,f,g,h,t1,t2, cc;
    for (int i = 0; i < 16; i++)
        w[i] = (p[i*4]<<24)|(p[i*4+1]<<16)|(p[i*4+2]<<8)|p[i*4+3];
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = rotr(w[i-15],7)^rotr(w[i-15],18)^(w[i-15]>>3);
        uint32_t s1 = rotr(w[i-2],17)^rotr(w[i-2],19)^(w[i-2]>>10);
        w[i] = w[i-16]+s0+w[i-7]+s1;
    }
    a=c->s[0];b=c->s[1];cc=c->s[2];d=c->s[3];e=c->s[4];f=c->s[5];g=c->s[6];h=c->s[7];
    for (int i = 0; i < 64; i++) {
        uint32_t S1 = rotr(e,6)^rotr(e,11)^rotr(e,25);
        uint32_t ch = (e&f)^((~e)&g);
        t1 = h+S1+ch+K256[i]+w[i];
        uint32_t S0 = rotr(a,2)^rotr(a,13)^rotr(a,22);
        uint32_t maj = (a&b)^(a&cc)^(b&cc);
        t2 = S0+maj;
        h=g;g=f;f=e;e=d+t1;d=cc;cc=b;b=a;a=t1+t2;
    }
    c->s[0]+=a;c->s[1]+=b;c->s[2]+=cc;c->s[3]+=d;c->s[4]+=e;c->s[5]+=f;c->s[6]+=g;c->s[7]+=h;
}

static void sha256_update(sha256_ctx *c, const uint8_t *p, size_t len) {
    c->len += len;
    while (len) {
        size_t take = 64 - c->n; if (take > len) take = len;
        memcpy(c->buf + c->n, p, take);
        c->n += take; p += take; len -= take;
        if (c->n == 64) { sha256_block(c, c->buf); c->n = 0; }
    }
}

static void sha256_final(sha256_ctx *c, uint8_t out[32]) {
    uint64_t bits = c->len * 8;
    uint8_t pad = 0x80;
    sha256_update(c, &pad, 1);
    uint8_t z = 0;
    while (c->n != 56) sha256_update(c, &z, 1);
    uint8_t lb[8];
    for (int i = 0; i < 8; i++) lb[i] = (uint8_t)(bits >> (56 - i*8));
    sha256_update(c, lb, 8);
    for (int i = 0; i < 8; i++) {
        out[i*4]   = (uint8_t)(c->s[i] >> 24);
        out[i*4+1] = (uint8_t)(c->s[i] >> 16);
        out[i*4+2] = (uint8_t)(c->s[i] >> 8);
        out[i*4+3] = (uint8_t)(c->s[i]);
    }
}

void sha256(const uint8_t *data, size_t len, uint8_t hash[32]) {
    sha256_ctx c; sha256_init(&c); sha256_update(&c, data, len); sha256_final(&c, hash);
}

/* ===================================================================== */
/* HMAC-SHA256 / PBKDF2                                                  */
/* ===================================================================== */
void hmac_sha256(const uint8_t *key, size_t key_len,
                 const uint8_t *data, size_t data_len, uint8_t out[32]) {
    uint8_t k[64], ipad[64], opad[64], inner[32];
    memset(k, 0, 64);
    if (key_len > 64) sha256(key, key_len, k);
    else memcpy(k, key, key_len);
    for (int i = 0; i < 64; i++) { ipad[i] = k[i]^0x36; opad[i] = k[i]^0x5c; }
    sha256_ctx c;
    sha256_init(&c); sha256_update(&c, ipad, 64); sha256_update(&c, data, data_len);
    sha256_final(&c, inner);
    sha256_init(&c); sha256_update(&c, opad, 64); sha256_update(&c, inner, 32);
    sha256_final(&c, out);
}

void pbkdf2_sha256(const uint8_t *password, size_t pass_len,
                   const uint8_t *salt, size_t salt_len,
                   uint32_t iterations, uint8_t *out, size_t out_len) {
    uint32_t blocks = (uint32_t)((out_len + 31) / 32);
    uint8_t U[32], T[32], saltblk[256];
    for (uint32_t i = 1; i <= blocks; i++) {
        size_t sl = salt_len < 252 ? salt_len : 252;
        memcpy(saltblk, salt, sl);
        saltblk[sl]   = (uint8_t)(i >> 24); saltblk[sl+1] = (uint8_t)(i >> 16);
        saltblk[sl+2] = (uint8_t)(i >> 8);  saltblk[sl+3] = (uint8_t)i;
        hmac_sha256(password, pass_len, saltblk, sl + 4, U);
        memcpy(T, U, 32);
        for (uint32_t j = 1; j < iterations; j++) {
            hmac_sha256(password, pass_len, U, 32, U);
            for (int k2 = 0; k2 < 32; k2++) T[k2] ^= U[k2];
        }
        size_t off = (i - 1) * 32;
        size_t cp = (out_len - off) < 32 ? (out_len - off) : 32;
        memcpy(out + off, T, cp);
    }
}

/* ===================================================================== */
/* AES-256 (FIPS-197)                                                    */
/* ===================================================================== */
static const uint8_t SBOX[256] = {
0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16};

static uint8_t xtime(uint8_t x) { return (uint8_t)((x << 1) ^ ((x >> 7) * 0x1b)); }

typedef struct { uint8_t rk[240]; } aes_key;  /* 15 round keys */

static void aes256_expand(const uint8_t key[32], aes_key *ks) {
    memcpy(ks->rk, key, 32);
    uint8_t rcon = 1;
    for (int i = 8; i < 60; i++) {
        uint8_t t[4];
        memcpy(t, ks->rk + (i-1)*4, 4);
        if (i % 8 == 0) {
            uint8_t tmp = t[0]; t[0]=SBOX[t[1]]^rcon; t[1]=SBOX[t[2]]; t[2]=SBOX[t[3]]; t[3]=SBOX[tmp];
            rcon = xtime(rcon);
        } else if (i % 8 == 4) {
            for (int j = 0; j < 4; j++) t[j] = SBOX[t[j]];
        }
        for (int j = 0; j < 4; j++)
            ks->rk[i*4+j] = ks->rk[(i-8)*4+j] ^ t[j];
    }
}

static void aes256_encrypt_block(const aes_key *ks, const uint8_t in[16], uint8_t out[16]) {
    uint8_t s[16];
    memcpy(s, in, 16);
    for (int i = 0; i < 16; i++) s[i] ^= ks->rk[i];
    for (int round = 1; round <= 14; round++) {
        for (int i = 0; i < 16; i++) s[i] = SBOX[s[i]];          /* SubBytes */
        uint8_t t[16];                                          /* ShiftRows */
        t[0]=s[0]; t[1]=s[5]; t[2]=s[10]; t[3]=s[15];
        t[4]=s[4]; t[5]=s[9]; t[6]=s[14]; t[7]=s[3];
        t[8]=s[8]; t[9]=s[13]; t[10]=s[2]; t[11]=s[7];
        t[12]=s[12]; t[13]=s[1]; t[14]=s[6]; t[15]=s[11];
        memcpy(s, t, 16);
        if (round != 14) {                                      /* MixColumns */
            for (int c = 0; c < 4; c++) {
                uint8_t *col = s + c*4;
                uint8_t a0=col[0],a1=col[1],a2=col[2],a3=col[3];
                col[0]=(uint8_t)(xtime(a0)^(xtime(a1)^a1)^a2^a3);
                col[1]=(uint8_t)(a0^xtime(a1)^(xtime(a2)^a2)^a3);
                col[2]=(uint8_t)(a0^a1^xtime(a2)^(xtime(a3)^a3));
                col[3]=(uint8_t)((xtime(a0)^a0)^a1^a2^xtime(a3));
            }
        }
        for (int i = 0; i < 16; i++) s[i] ^= ks->rk[round*16 + i];  /* AddRoundKey */
    }
    memcpy(out, s, 16);
}

/* ===================================================================== */
/* GHASH / GCM                                                          */
/* ===================================================================== */
static void gf_mult(const uint8_t X[16], const uint8_t Y[16], uint8_t out[16]) {
    uint8_t Z[16] = {0}, V[16];
    memcpy(V, Y, 16);
    for (int i = 0; i < 128; i++) {
        if ((X[i/8] >> (7 - (i%8))) & 1)
            for (int j = 0; j < 16; j++) Z[j] ^= V[j];
        int lsb = V[15] & 1;
        for (int j = 15; j > 0; j--) V[j] = (uint8_t)((V[j] >> 1) | (V[j-1] << 7));
        V[0] >>= 1;
        if (lsb) V[0] ^= 0xe1;
    }
    memcpy(out, Z, 16);
}

static void ghash(const uint8_t H[16], uint8_t X[16], const uint8_t *data, size_t len) {
    uint8_t blk[16], tmp[16];
    size_t full = len / 16, rem = len % 16;
    for (size_t i = 0; i < full; i++) {
        for (int j = 0; j < 16; j++) X[j] ^= data[i*16 + j];
        gf_mult(X, H, tmp); memcpy(X, tmp, 16);
    }
    if (rem) {
        memset(blk, 0, 16); memcpy(blk, data + full*16, rem);
        for (int j = 0; j < 16; j++) X[j] ^= blk[j];
        gf_mult(X, H, tmp); memcpy(X, tmp, 16);
    }
}

static void inc32(uint8_t ctr[16]) {
    for (int i = 15; i >= 12; i--) { if (++ctr[i]) break; }
}

static void gctr(const aes_key *ks, const uint8_t icb[16],
                 const uint8_t *in, size_t len, uint8_t *out) {
    uint8_t ctr[16], ks_block[16];
    memcpy(ctr, icb, 16);
    size_t off = 0;
    while (off < len) {
        aes256_encrypt_block(ks, ctr, ks_block);
        size_t n = (len - off) < 16 ? (len - off) : 16;
        for (size_t j = 0; j < n; j++) out[off+j] = in[off+j] ^ ks_block[j];
        inc32(ctr);
        off += n;
    }
}

static void gcm_core(const uint8_t key[32], const uint8_t iv[12],
                     const uint8_t *aad, size_t aad_len,
                     const uint8_t *cipher, size_t len, uint8_t tag[16]) {
    aes_key ks; aes256_expand(key, &ks);
    uint8_t H[16] = {0}, zero[16] = {0};
    aes256_encrypt_block(&ks, zero, H);
    uint8_t X[16] = {0};
    ghash(H, X, aad, aad_len);
    ghash(H, X, cipher, len);
    uint8_t lenblk[16];
    uint64_t aad_bits = (uint64_t)aad_len * 8, c_bits = (uint64_t)len * 8;
    for (int i = 0; i < 8; i++) lenblk[i]   = (uint8_t)(aad_bits >> (56 - i*8));
    for (int i = 0; i < 8; i++) lenblk[8+i] = (uint8_t)(c_bits   >> (56 - i*8));
    for (int j = 0; j < 16; j++) X[j] ^= lenblk[j];
    uint8_t tmp[16]; gf_mult(X, H, tmp); memcpy(X, tmp, 16);
    uint8_t J0[16]; memcpy(J0, iv, 12); J0[12]=0; J0[13]=0; J0[14]=0; J0[15]=1;
    uint8_t ekJ0[16]; aes256_encrypt_block(&ks, J0, ekJ0);
    for (int j = 0; j < 16; j++) tag[j] = ekJ0[j] ^ X[j];
}

int aes256_gcm_encrypt(const uint8_t key[32], const uint8_t iv[12],
                       const uint8_t *aad, size_t aad_len,
                       const uint8_t *plain, size_t len,
                       uint8_t *cipher, uint8_t tag[16]) {
    aes_key ks; aes256_expand(key, &ks);
    uint8_t J0[16]; memcpy(J0, iv, 12); J0[12]=0; J0[13]=0; J0[14]=0; J0[15]=1;
    uint8_t icb[16]; memcpy(icb, J0, 16); inc32(icb);
    gctr(&ks, icb, plain, len, cipher);
    gcm_core(key, iv, aad, aad_len, cipher, len, tag);
    return 0;
}

int aes256_gcm_decrypt(const uint8_t key[32], const uint8_t iv[12],
                       const uint8_t *aad, size_t aad_len,
                       const uint8_t *cipher, size_t len,
                       const uint8_t tag[16], uint8_t *plain) {
    uint8_t expected[16];
    gcm_core(key, iv, aad, aad_len, cipher, len, expected);
    if (!timing_safe_compare(expected, tag, 16)) return 0;  /* auth failure */
    aes_key ks; aes256_expand(key, &ks);
    uint8_t J0[16]; memcpy(J0, iv, 12); J0[12]=0; J0[13]=0; J0[14]=0; J0[15]=1;
    uint8_t icb[16]; memcpy(icb, J0, 16); inc32(icb);
    gctr(&ks, icb, cipher, len, plain);
    return 1;
}

/* ===================================================================== */
/* Constant-time compare                                                */
/* ===================================================================== */
int timing_safe_compare(const void *a, const void *b, size_t len) {
    const volatile uint8_t *pa = (const volatile uint8_t *)a;
    const volatile uint8_t *pb = (const volatile uint8_t *)b;
    uint8_t diff = 0;
    for (size_t i = 0; i < len; i++) diff |= (uint8_t)(pa[i] ^ pb[i]);
    return diff == 0;  /* 1 if equal, 0 otherwise */
}
