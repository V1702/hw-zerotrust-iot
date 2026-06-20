-- ZTIoT Gateway — PostgreSQL schema (Phase 10, Task 10.6)
-- Authoritative DDL for the five core tables. Applied by gateway/db/migrate.py
-- (psycopg2) and mirrored by the Alembic migration in
-- gateway/db/migrations/versions/0001_initial_schema.py.

CREATE TABLE IF NOT EXISTS devices (
    device_id        VARCHAR(64)  PRIMARY KEY,
    device_class     VARCHAR(64)  NOT NULL DEFAULT 'esp32_v1',
    firmware_hash    VARCHAR(128) NOT NULL DEFAULT '',
    trust_level      VARCHAR(16)  NOT NULL DEFAULT 'unverified',
    status           VARCHAR(16)  NOT NULL DEFAULT 'enrolled',
    segment_id       VARCHAR(64),
    enrolled_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    last_seen        TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS certificates (
    serial           BIGINT       PRIMARY KEY,
    device_id        VARCHAR(64)  NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    thumbprint       VARCHAR(128) NOT NULL UNIQUE,
    not_before       TIMESTAMPTZ  NOT NULL,
    not_after        TIMESTAMPTZ  NOT NULL,
    revoked          BOOLEAN      NOT NULL DEFAULT FALSE,
    revoked_reason   VARCHAR(128),
    issued_at        TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_certificates_device ON certificates(device_id);

CREATE TABLE IF NOT EXISTS auth_events (
    id               BIGSERIAL    PRIMARY KEY,
    device_id        VARCHAR(64)  NOT NULL,
    event            VARCHAR(48)  NOT NULL,
    success          BOOLEAN      NOT NULL,
    trust_level      VARCHAR(16),
    request_id       VARCHAR(64),
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_auth_events_device ON auth_events(device_id, created_at);

CREATE TABLE IF NOT EXISTS attack_incidents (
    id               BIGSERIAL    PRIMARY KEY,
    device_id        VARCHAR(64)  NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    attack_type      VARCHAR(32)  NOT NULL,
    confidence       DOUBLE PRECISION NOT NULL DEFAULT 0,
    risk_level       VARCHAR(16)  NOT NULL DEFAULT 'LOW',
    response_action  VARCHAR(48),
    response_time_ms DOUBLE PRECISION,
    detected_at      TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_attack_incidents_device ON attack_incidents(device_id, detected_at);

CREATE TABLE IF NOT EXISTS policy_violations (
    id               BIGSERIAL    PRIMARY KEY,
    device_id        VARCHAR(64)  NOT NULL,
    policy_id        VARCHAR(64),
    action           VARCHAR(128) NOT NULL,
    decision         VARCHAR(16)  NOT NULL,
    risk_score       DOUBLE PRECISION,
    reason           VARCHAR(256),
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_policy_violations_device ON policy_violations(device_id, created_at);
