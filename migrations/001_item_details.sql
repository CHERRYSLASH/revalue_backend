-- Adds second-hand item details to products. Safe to run more than once.
-- Run with: psql -U postgres -d revaluedb -f migrations/001_item_details.sql
ALTER TABLE products ADD COLUMN IF NOT EXISTS size VARCHAR;
ALTER TABLE products ADD COLUMN IF NOT EXISTS condition VARCHAR;
ALTER TABLE products ADD COLUMN IF NOT EXISTS original_price DOUBLE PRECISION;
ALTER TABLE products ADD COLUMN IF NOT EXISTS seller_name VARCHAR;

-- Sample details for the first four products, only where nothing is set yet.
UPDATE products AS p
SET size = COALESCE(p.size, v.size),
    condition = COALESCE(p.condition, v.condition),
    original_price = COALESCE(p.original_price, v.original_price),
    seller_name = COALESCE(p.seller_name, v.seller_name)
FROM (VALUES
    (1, 'Oversized Denim Jacket',  'L',  'Good',          140.0, 'Maya'),
    (2, 'Tech-Fleece Joggers',     'M',  'Like new',       90.0, 'Arjun'),
    (3, 'Slim-Fit Linen Shirt',    'M',  'Good',           75.0, 'Leo'),
    (4, 'Graphic Heavyweight Tee', 'XL', 'New with tags',  50.0, 'Maya')
) AS v (id, name, size, condition, original_price, seller_name)
WHERE p.id = v.id AND p.name = v.name;
