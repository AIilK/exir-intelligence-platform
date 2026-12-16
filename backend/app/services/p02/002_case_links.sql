BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS case_links (
    order_key TEXT NOT NULL REFERENCES cases(case_key),
    supply_key TEXT NOT NULL REFERENCES cases(case_key),
    author INTEGER NOT NULL, at TEXT NOT NULL, reason TEXT NOT NULL,
    PRIMARY KEY(order_key,supply_key)
);
CREATE INDEX IF NOT EXISTS case_links_supply ON case_links(supply_key,order_key);
PRAGMA user_version=2;
COMMIT;
