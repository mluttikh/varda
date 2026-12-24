-- The rows the questions on the logistics example are asked of. Made by
-- arithmetic, so they are the same every time, and made such that a likely
-- mistake gives another answer: tests/test_bench.py checks that it does.

INSERT INTO mart.dim_date
SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER), CAST(d AS DATE), year(d),
       strftime(d, '%Y-%m'), strftime(d, '%A')
FROM generate_series(DATE '2026-01-01', DATE '2026-04-30', INTERVAL 1 DAY) t(d);

INSERT INTO mart.dim_party VALUES
    (1, 'P-1042', 'Van Dijk Flowers', 'NL'),
    (2, 'P-2210', 'Nordlys Interiør', 'NO'),
    (3, 'P-3001', 'Jansen Tuincentrum', 'NL'),
    (4, 'P-3050', 'Bergen Bakeri', 'NO'),
    (5, 'P-4100', 'Müller Garten', 'DE'),
    (6, 'P-5000', 'Lindqvist Hem', 'SE');

INSERT INTO mart.dim_carrier VALUES
    (1, 'ACMR', 'Rhine Road Freight'),
    (2, 'NSEA', 'North Sea Lines'),
    (3, 'BLTA', 'Baltic Air Cargo'),
    (4, 'ALPR', 'Alpine Rail');

INSERT INTO mart.dim_transport_mode VALUES
    (1, 'ROAD', 'Road transport'),
    (2, 'RAIL', 'Rail transport'),
    (3, 'SEA', 'Sea transport'),
    (4, 'AIR', 'Air transport');

INSERT INTO mart.dim_shipping_unit_type VALUES
    (1, 'PAL', 1200), (2, 'EUR', 1000), (3, 'C20', 24000),
    (4, 'C40', 30480), (5, 'PCL', 31.5);

INSERT INTO mart.dim_warehouse VALUES
    (1, 'AMS1', 'Amsterdam North', 'DC'),
    (2, 'RTM2', 'Rotterdam Quay', 'XD'),
    (3, 'UTR3', 'Utrecht East', 'FC'),
    (4, 'VEN4', 'Venlo South', 'XD');

INSERT INTO mart.dim_storage_location VALUES
    (1, 'AMS1-A12-032', 'RACK'), (2, 'AMS1-S01-014', 'SHLF'),
    (3, 'RTM2-B02-001', 'RACK'), (4, 'UTR3-S04-007', 'SHLF'),
    (5, 'VEN4-A01-003', 'RACK');

INSERT INTO mart.dim_sku VALUES
    (1, 'TUL-RED-50', 'Tulip bulbs, red, 50 pieces'),
    (2, 'TUL-YEL-50', 'Tulip bulbs, yellow, 50 pieces'),
    (3, 'DAF-MIX-25', 'Daffodil bulbs, mixed, 25 pieces');

-- Shipment 1 to 58, each of one to four units.
INSERT INTO mart.fct_shipment_unit
SELECT kind, printf('S-26-%06d', i), n,
       CASE kind
           WHEN 1 THEN 610 + (i * 37 + n * 11) % 620
           WHEN 2 THEN 480 + (i * 53 + n * 7) % 560
           WHEN 3 THEN 9000 + (i * 71) % 4000
           WHEN 4 THEN 15000 + (i * 97) % 9000
           ELSE 4.5 + (i * 3 + n) % 29
       END
FROM (
    SELECT i, n, 1 + (i * 3 + n * n) % 5 AS kind
    FROM generate_series(1, 58) s(i), generate_series(1, 4) u(n)
    WHERE n <= 1 + (i * 7) % 4
);

INSERT INTO mart.fct_shipment
SELECT CAST(strftime(DATE '2026-01-01' + CAST(i * 2 - i % 3 AS INTEGER),
                     '%Y%m%d') AS INTEGER),
       1 + (i * 3) % 5, 1 + (i * 2 + i // 5) % 5,
       1 + i % 3, CASE WHEN i % 3 = 0 THEN 1 WHEN i % 3 = 1 THEN 3 ELSE 4 END,
       shipment_number, printf('TRK%07d', i * 9173),
       CASE WHEN i % 7 IN (0, 3) THEN 'RET' WHEN i % 7 IN (1, 5) THEN 'IN'
            ELSE 'OUT' END,
       count(*), sum(gross_weight_kg)
FROM (SELECT *, CAST(right(shipment_number, 6) AS INTEGER) AS i
      FROM mart.fct_shipment_unit)
GROUP BY i, shipment_number;

-- Each day until 20 April: the last month is not over yet.
INSERT INTO mart.fct_inventory_snapshot
SELECT date_key,
       CASE l WHEN 1 THEN 1 WHEN 2 THEN 1 WHEN 3 THEN 2 WHEN 4 THEN 3 ELSE 4 END,
       l, s,
       120 + l * 40 + s * 15
           + (dayofyear(calendar_date) * (7 + 2 * l + 3 * s)) % 90
FROM mart.dim_date, generate_series(1, 5) a(l), generate_series(1, 3) b(s)
WHERE calendar_date <= DATE '2026-04-20';
