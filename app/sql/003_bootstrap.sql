CREATE TABLE IF NOT EXISTS bootstrap_attempts (
    id BIGINT PRIMARY KEY CHECK(id=1),
    started_at BIGINT NOT NULL,
    attempts BIGINT NOT NULL
);
