-- The rows the questions on the retail example are asked of. Made by
-- arithmetic, so they are the same every time, and made such that a likely
-- mistake gives another answer: tests/test_bench.py checks that it does.

-- The books run from July: FY25 is July 2024 to June 2025.
INSERT INTO mart.dim_date
SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER), CAST(d AS DATE), year(d),
       strftime(d, '%Y-%m'), year(d + INTERVAL 6 MONTH),
       printf('FY%02d-Q%d', year(d + INTERVAL 6 MONTH) % 100,
              quarter(d + INTERVAL 6 MONTH)),
       strftime(d, '%A')
FROM generate_series(DATE '2024-01-01', DATE '2025-12-31', INTERVAL 1 DAY) t(d);

-- Seven customers, of which three moved: ten versions.
INSERT INTO mart.dim_customer
SELECT key, CAST(printf('00000000-0000-4000-8000-%012d', durable) AS UUID),
       durable, name, country, CAST(since AS TIMESTAMP),
       CAST(until AS TIMESTAMP), until IS NULL
FROM (VALUES
    (1, 501, 'Ada Visser', 'NL', '2024-01-01', '2024-10-01'),
    (2, 501, 'Ada Visser', 'BE', '2024-10-01', NULL),
    (3, 502, 'Bram Smit', 'NL', '2024-01-01', NULL),
    (4, 503, 'Chiara Conti', 'IT', '2024-01-01', '2025-03-15'),
    (5, 503, 'Chiara Conti', 'NL', '2025-03-15', NULL),
    (6, 504, 'Derya Aydin', 'DE', '2024-01-01', NULL),
    (7, 505, 'Emil Nowak', 'DE', '2024-01-01', '2025-07-01'),
    (8, 505, 'Emil Nowak', 'BE', '2025-07-01', NULL),
    (9, 506, 'Fatima Haddad', 'BE', '2024-01-01', NULL),
    (10, 507, 'Gijs Mulder', 'NL', '2024-01-01', NULL)
) v(key, durable, name, country, since, until);

INSERT INTO mart.dim_segment VALUES
    (1, 'FAM', 'Families'), (2, 'BIZ', 'Small business'),
    (3, 'STU', 'Students');

INSERT INTO mart.bridge_customer_segment VALUES
    (1, 1, 0.5), (1, 2, 0.5), (2, 1, 0.5), (2, 2, 0.5),
    (3, 1, 1), (4, 3, 1), (5, 2, 0.25), (5, 3, 0.75),
    (6, 1, 0.4), (6, 2, 0.4), (6, 3, 0.2), (7, 2, 1), (8, 2, 1),
    (9, 1, 1), (10, 1, 0.7), (10, 3, 0.3);

INSERT INTO mart.dim_product VALUES
    (1, 'SKU-100', 'Trail jacket', 'Norrland', 'Outdoor', 'Clothing'),
    (2, 'SKU-200', 'City jacket', 'Norrland', 'Clothing', NULL),
    (3, 'SKU-300', 'Camping stove', 'Brander', 'Outdoor', 'Kitchen'),
    (4, 'SKU-400', 'Moka pot', 'Brander', 'Kitchen', NULL),
    (5, 'SKU-500', 'Head torch', 'Lumio', 'Outdoor', NULL);

INSERT INTO mart.dim_store VALUES
    (1, 'UTR', 'Utrecht Centre', 'Utrecht', 'NL'),
    (2, 'GNT', 'Ghent Market', 'East Flanders', 'BE'),
    (3, 'NL-WEB', 'Acorn Netherlands', NULL, 'NL'),
    (4, 'BE-WEB', 'Acorn Belgium', NULL, 'BE');

-- 140 receipts of one to three lines, one in four with ten percent off.
INSERT INTO mart.fct_sale
SELECT date_key, c.customer_key, durable, product, 1 + (r * 5) % 4,
       printf('R-%05d', r), quantity,
       round(quantity * price * CASE WHEN r % 4 = 0 THEN 0.9 ELSE 1 END, 2),
       price
FROM (
    SELECT r, 501 + (r * 3) % 7 AS durable, 1 + (r + line * 2) % 5 AS product,
           1 + (r * line) % 6 AS quantity,
           DATE '2024-01-03' + CAST(r * 5 AS INTEGER) AS sold
    FROM generate_series(1, 140) s(r), generate_series(1, 3) l(line)
    WHERE line <= 1 + r % 3
)
JOIN (VALUES (1, 149.95), (2, 119.50), (3, 64.00), (4, 32.75), (5, 24.90))
    p(product_, price) ON product_ = product
JOIN mart.dim_date ON calendar_date = sold
JOIN mart.dim_customer c ON customer_durable_key = durable
    AND sold >= valid_from AND (valid_to IS NULL OR sold < valid_to);

-- The last quarter of 2025, each day.
INSERT INTO mart.fct_inventory
SELECT date_key, p, s,
       20 + p * 6 + s * 9 + (dayofyear(calendar_date) * (3 + p + 2 * s)) % 40
FROM mart.dim_date, generate_series(1, 5) a(p), generate_series(1, 4) b(s)
WHERE calendar_date >= DATE '2025-10-01';
