| family | files | broker instance + config | CA it trusted | same-run accept-good | layer | verdict |
|---|---|---|---|---|---|---|
| batch_summary | 5 | (summary of the raw files) | (see the raw files) | 5/5 | not recorded | can-fail |
| broker_ca_mismatch | 4 | BOTH lab families (r2_default eclipse-mosquitto default conf; r1_goauth mosquitto-go-auth) via deployment/r2/broker_ca_mismatch.py | per-run lab PKI; mutation stages a DIFFERENT CA | 4/4 | not recorded | can-fail |
| ca_proof (host) | 4 | HOST default broker: docker-compose.yml `mosquitto` (config/mosquitto/mosquitto.conf, certs staged by prepare_certs.sh), 8883 | certs/ hierarchy (2026-08-08 root + intermediate, key in ztiot-ca-token); re-staged 2026-10-13 (it had trusted the retired 2026-06-19 hierarchy before) | 4/4 | not recorded | can-fail |
| crash_window | 10 | R2 lab broker: eclipse-mosquitto:2.0, DEFAULT config/mosquitto/mosquitto.conf (crl_file, require_certificate) in that family's compose file | per-run lab PKI (deployment/r2/revocation_pki.py), same CA as that run's gateway | 10/10 | not recorded | can-fail |
| crl_hsm_proof | 6 | R2 lab broker: eclipse-mosquitto:2.0, DEFAULT config/mosquitto/mosquitto.conf (crl_file, require_certificate) in that family's compose file | per-run lab PKI (deployment/r2/revocation_pki.py), same CA as that run's gateway | 6/6 | not recorded | can-fail |
| power_loss | 1183 | R2 lab broker: eclipse-mosquitto:2.0, DEFAULT config/mosquitto/mosquitto.conf (crl_file, require_certificate) in that family's compose file | per-run lab PKI (deployment/r2/revocation_pki.py), same CA as that run's gateway | 1183/1183 | not recorded | accept-only, can-fail |
| r2_revocation_default_broker | 2 | R2 lab broker: eclipse-mosquitto:2.0, DEFAULT config/mosquitto/mosquitto.conf (crl_file, require_certificate) in that family's compose file | per-run lab PKI (deployment/r2/revocation_pki.py), same CA as that run's gateway | 2/2 | mqtt | can-fail |
| verify_r1 | 58 | R1 lab broker: mosquitto + mosquitto-go-auth, deployment/r1/mosquitto.r1.conf (deployment/r1/docker-compose.r1.yml `broker`), 8883 mTLS + JWT | per-run lab PKI (deployment/r1/pki_init.py), same CA as that run's gateway | 58/58 | mqtt | can-fail |
| verify_r2 | 1 | R2 lab broker: eclipse-mosquitto:2.0, DEFAULT config/mosquitto/mosquitto.conf (crl_file, require_certificate) in that family's compose file | per-run lab PKI (deployment/r2/revocation_pki.py), same CA as that run's gateway | 1/1 | not recorded | can-fail |
| vm_power_loss | 13 | R2 lab broker in the QEMU guest: mosquitto, DEFAULT config/mosquitto/mosquitto.conf | per-run lab PKI (deployment/r2/revocation_pki.py) inside the guest | 13/13 | not recorded | accept-only, can-fail |

COULD-NOT-FAIL files:
- none
