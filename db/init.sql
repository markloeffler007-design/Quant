CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE btc_candles (
    open_time timestamptz PRIMARY KEY,
    return_pct real NOT NULL,
    CHECK (open_time = date_bin('5 minutes', open_time, '1970-01-01 00:00:00+00'))
);

CREATE TABLE btc_sequences (
    sequence_start timestamptz PRIMARY KEY REFERENCES btc_candles (open_time),
    embedding vector(40) NOT NULL,
    next_returns vector(20) NOT NULL
);
