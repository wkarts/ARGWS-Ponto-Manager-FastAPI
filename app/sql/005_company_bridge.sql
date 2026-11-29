-- Company-wide Connector Bridge v3; ID bindings are populated only by the
-- existing authoritative inventory flow or an explicit legacy snapshot import.
CREATE TABLE company_bridge_identity (
    company_id BIGINT PRIMARY KEY REFERENCES company(id),
    uid TEXT NOT NULL UNIQUE CHECK(length(uid)=36)
);

CREATE TABLE company_bridge_receiver (
    company_id BIGINT PRIMARY KEY REFERENCES company_bridge_identity(company_id),
    token_hash BYTEA NOT NULL UNIQUE CHECK(octet_length(token_hash)=32),
    issued_at TEXT NOT NULL DEFAULT (to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
);

CREATE TABLE connector_device_identity (
    device_id BIGINT PRIMARY KEY REFERENCES device(id) ON DELETE CASCADE,
    local_uuid TEXT NOT NULL UNIQUE CHECK(length(local_uuid)=36)
);

-- The original SQLite trigger checks the company on insertion; the native
-- composite FK enforces the same binding for inserts, updates and restores.
ALTER TABLE connector_push_delivery ADD CONSTRAINT connector_push_delivery_company_receipt
    UNIQUE(company_id, establishment_id, delivery_id);

CREATE TABLE company_bridge_delivery (
    company_id BIGINT NOT NULL REFERENCES company(id),
    delivery_id TEXT NOT NULL,
    establishment_id BIGINT NOT NULL,
    PRIMARY KEY(company_id,delivery_id),
    CONSTRAINT company_bridge_delivery_exact_company FOREIGN KEY(company_id,establishment_id,delivery_id)
        REFERENCES connector_push_delivery(company_id,establishment_id,delivery_id)
);
