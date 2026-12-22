-- Adds requests to buy, and whether a product is for sale, reserved or sold.
-- Safe to run more than once. Existing products become "for sale".

ALTER TABLE products ADD COLUMN IF NOT EXISTS status VARCHAR NOT NULL DEFAULT 'for_sale';

CREATE TABLE IF NOT EXISTS purchase_requests (
    id SERIAL PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    buyer_id INTEGER NOT NULL REFERENCES users(id),
    status VARCHAR NOT NULL DEFAULT 'waiting',
    UNIQUE (product_id, buyer_id)
);
