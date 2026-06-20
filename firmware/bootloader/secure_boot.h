/**
 * secure_boot.h — verified-boot interface for the ZTIoT device (Task 9.4).
 */
#ifndef ZTIOT_SECURE_BOOT_H
#define ZTIOT_SECURE_BOOT_H

#include <stdint.h>
#include <stddef.h>

/* Verify the firmware image: measured hash vs. signed reference, anti-rollback
 * counter, and hardware root-of-trust. Returns 1 on success, 0 on failure. */
int secure_boot_verify(void);

/* Persist/advance the monotonic anti-rollback boot counter. */
void update_boot_counter(void);

/* Current firmware version string (semver). */
const char *get_firmware_version(void);

/* Permanently lock the boot configuration (eFuse burn on real HW). */
int lock_boot_config(void);

/* Host-test hook: point the verifier at an image file + expected version. */
void secure_boot_set_image(const char *path);

#endif /* ZTIOT_SECURE_BOOT_H */
