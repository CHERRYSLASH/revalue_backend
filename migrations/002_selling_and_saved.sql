-- Links products to the account selling them, allows several photos, and adds saved items.
-- Safe to run more than once. Existing products keep their values and have no seller account.

ALTER TABLE products ADD COLUMN IF NOT EXISTS seller_id INTEGER REFERENCES users(id);
ALTER TABLE products ADD COLUMN IF NOT EXISTS photos JSON;

CREATE TABLE IF NOT EXISTS saved_items (
    user_id INTEGER NOT NULL REFERENCES users(id),
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, product_id)
);
