-- The rows the questions on the energy supplier are asked of. Made by
-- arithmetic, so they are the same every time, and made such that a likely
-- mistake gives another answer: tests/test_bench.py checks that it does.

INSERT INTO mart.D_DT BY NAME
SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER) AS DT_SK, CAST(d AS DATE) AS DT,
       year(d) AS YR, strftime(d, '%Y-%m') AS MTH_CD,
       dayofweek(d) IN (0, 6) AS WKND_IND
FROM generate_series(DATE '2024-01-01', DATE '2025-12-31', INTERVAL 1 DAY) t(d);

-- Fourteen customers. Four changed their group or name: eighteen versions.
INSERT INTO mart.D_CUST BY NAME
SELECT key AS CUST_SK, dk AS CUST_DK, 'C' || (1000 + dk) AS CUST_NO,
       name AS CUST_NM, grp AS GRP_CD, CAST(since AS TIMESTAMP) AS VLD_FR,
       CAST(until AS TIMESTAMP) AS VLD_TO, until IS NULL AS CUR_IND
FROM (VALUES
    (1, 1, 'A. de Boer', 'R', '2024-01-01', NULL),
    (2, 2, 'B. Yilmaz', 'R', '2024-01-01', '2025-04-10'),
    (3, 2, 'Yilmaz Bakery', 'S', '2025-04-10', NULL),
    (4, 3, 'C. Jansen', 'R', '2024-01-01', NULL),
    (5, 4, 'D. Okafor', 'R', '2024-01-01', '2024-09-01'),
    (6, 4, 'D. Okafor-Smit', 'R', '2024-09-01', NULL),
    (7, 5, 'E. Visser', 'R', '2024-01-01', NULL),
    (8, 6, 'F. Maes', 'R', '2024-01-01', NULL),
    (9, 7, 'Garage Hendriks', 'S', '2024-01-01', '2025-08-15'),
    (10, 7, 'Hendriks Mobility', 'L', '2025-08-15', NULL),
    (11, 8, 'Hotel Zeezicht', 'S', '2024-01-01', NULL),
    (12, 9, 'Inkt Printers', 'S', '2024-01-01', NULL),
    (13, 10, 'Jumbo Cold Store', 'L', '2024-01-01', NULL),
    (14, 11, 'Kemp Steel', 'S', '2024-01-01', '2024-07-01'),
    (15, 11, 'Kemp Steel', 'L', '2024-07-01', NULL),
    (16, 12, 'Laundry Lely', 'S', '2024-01-01', NULL),
    (17, 13, 'Head office', 'O', '2024-01-01', NULL),
    (18, 14, 'Pumping station North', 'O', '2024-01-01', NULL)
) v(key, dk, name, grp, since, until);

-- Twenty-two connections, and who has each of them.
CREATE TEMP TABLE has AS
SELECT * FROM (VALUES
    (1, 1, 'E', 'North', 1), (2, 1, 'G', 'North', 2), (3, 2, 'E', 'North', 1),
    (4, 2, 'G', 'North', 2), (5, 3, 'E', 'Harbour', 3),
    (6, 3, 'W', 'Harbour', 4), (7, 4, 'E', 'Harbour', 1),
    (8, 4, 'W', 'Harbour', 4), (9, 5, 'E', 'South', 3),
    (10, 6, 'E', 'South', 5), (11, 6, 'G', 'South', 2),
    (12, 7, 'E', 'South', 5), (13, 8, 'E', 'Harbour', 1),
    (14, 8, 'W', 'Harbour', 4), (15, 9, 'E', 'North', 3),
    (16, 10, 'E', 'Harbour', 5), (17, 10, 'E', 'South', 5),
    (18, 11, 'E', 'North', 5), (19, 11, 'G', 'North', 2),
    (20, 12, 'E', 'South', 1), (21, 13, 'E', 'Harbour', 3),
    (22, 14, 'E', 'North', 3)
) v(conn, dk, commodity, district, product);

INSERT INTO mart.D_CONN BY NAME
SELECT conn AS CONN_SK, '8716000000000' || printf('%05d', conn * 137) AS EAN_NO,
       commodity AS CMDTY_CD, district AS DIST_NM
FROM has;

INSERT INTO mart.D_PROD BY NAME
SELECT * FROM (VALUES
    (1, 'P-100', 'Steady', 'F', FALSE), (2, 'P-200', 'Gas Quarter', 'V', FALSE),
    (3, 'P-300', 'Wind Steady', 'F', TRUE), (4, 'P-400', 'City Heat', 'V', FALSE),
    (5, 'P-500', 'Market Hour', 'D', TRUE)
) v(PROD_SK, PROD_CD, PROD_NM, PRC_TP_CD, GRN_IND);

INSERT INTO mart.D_CHAN BY NAME
SELECT * FROM (VALUES (1, 'TEL', 'Telephone'), (2, 'CHAT', 'Chat'),
                      (3, 'DESK', 'Service desk')
) v(CHAN_SK, CHAN_CD, CHAN_NM);

INSERT INTO mart.D_CAUS BY NAME
SELECT * FROM (VALUES
    (1, 'DIG', 'Cable hit by digging', FALSE), (2, 'STM', 'Storm', FALSE),
    (3, 'MNT', 'Maintenance', TRUE), (4, 'AGE', 'Worn-out part', FALSE)
) v(CAUS_SK, CAUS_CD, CAUS_NM, PLND_IND);

INSERT INTO mart.D_MGR BY NAME
SELECT * FROM (VALUES (1, 'M01', 'Noor Peters'), (2, 'M02', 'Otis Blom'),
                      (3, 'M03', 'Pia Lund')
) v(MGR_SK, STF_NO, MGR_NM);

INSERT INTO mart.B_CUST_MGR BY NAME
SELECT * FROM (VALUES
    (3, 1, 1), (9, 1, 0.5), (9, 2, 0.5), (10, 1, 0.25), (10, 2, 0.75),
    (11, 2, 1), (12, 3, 1), (13, 2, 0.6), (13, 3, 0.4), (14, 3, 1),
    (15, 1, 0.2), (15, 2, 0.3), (15, 3, 0.5), (16, 1, 1)
) v(CUST_SK, MGR_SK, SHR);

-- The version of each customer that held on each day.
CREATE TEMP TABLE held AS
SELECT d.DT_SK AS day, d.DT AS dt, c.CUST_DK AS dk, c.CUST_SK AS cust
FROM mart.D_DT d JOIN mart.D_CUST c
  ON d.DT >= c.VLD_FR AND (c.VLD_TO IS NULL OR d.DT < c.VLD_TO);

INSERT INTO mart.F_USG_DLY BY NAME
SELECT h.day AS DT_SK, o.conn AS CONN_SK, h.cust AS CUST_SK,
       CASE WHEN o.conn % 5 = 0 THEN '2'
            WHEN (o.conn * 7 + dayofyear(h.dt)) % 11 = 0 THEN '3'
            ELSE '1' END AS BAS_CD,
       6 + o.conn % 7 + CASE WHEN o.dk IN (10, 11) THEN 240 ELSE 0 END
         + CASE WHEN month(h.dt) IN (11, 12, 1, 2, 3) AND o.commodity <> 'E'
                THEN 35 ELSE 0 END
         + (dayofyear(h.dt) * o.conn) % 9 * 0.5 AS QTY,
       1.5 + o.conn % 4 + (dayofyear(h.dt) * 3 + o.conn) % 13 * 0.25
         + CASE WHEN o.dk IN (10, 11) THEN 30 ELSE 0 END AS PK
FROM has o JOIN held h USING (dk);

-- Connection 9 has had a contract since March 2025, and 20 none after June.
INSERT INTO mart.F_CNTR_MTH BY NAME
SELECT h.day AS DT_SK, h.cust AS CUST_SK, o.conn AS CONN_SK,
       o.product AS PROD_SK, 'K-' || (5000 + o.conn) AS CNTR_NO,
       2500 + o.conn * 110 + month(h.dt) * 10
         + CASE WHEN o.dk IN (10, 11) THEN 90000 ELSE 0 END AS EXP_QTY,
       CASE WHEN (o.conn + month(h.dt)) % 3 = 0
            THEN 40 + o.conn * 5 + month(h.dt) ELSE 0 END AS BAL_AMT
FROM has o JOIN held h USING (dk)
WHERE h.dt = last_day(h.dt)
  AND NOT (o.conn = 9 AND h.dt < DATE '2025-03-01')
  AND NOT (o.conn = 20 AND h.dt > DATE '2025-06-30');

-- An invoice for each customer, on the fifth of the month after a quarter.
CREATE TEMP TABLE bill AS
SELECT h.day, h.dt, h.cust, h.dk,
       printf('I%02d%02d-%03d', year(h.dt) % 100, month(h.dt), h.dk) AS nr
FROM held h
WHERE day(h.dt) = 5 AND month(h.dt) IN (1, 4, 7, 10)
  AND h.dt > DATE '2024-02-01';

INSERT INTO mart.F_INV_LN BY NAME
SELECT b.day AS DT_SK, b.cust AS CUST_SK, o.conn AS CONN_SK, b.nr AS INV_NO,
       row_number() OVER (PARTITION BY b.nr ORDER BY o.conn, c.code) AS LN_NO,
       c.code AS CMP_CD,
       round(CASE c.code
           WHEN '10' THEN 110 + o.conn * 9 + month(b.dt) * 6
                          + CASE WHEN o.dk IN (10, 11) THEN 4100 ELSE 0 END
           WHEN '20' THEN 48 + o.conn % 3 * 11
           WHEN '30' THEN 31.5 + o.conn * 2 + month(b.dt)
           ELSE -12.5 - o.conn END, 2) AS AMT
FROM bill b JOIN has o USING (dk)
CROSS JOIN (VALUES ('10'), ('20'), ('30'), ('40')) c(code)
WHERE c.code <> '40' OR (o.conn + month(b.dt)) % 4 = 0;

INSERT INTO mart.F_INV BY NAME
SELECT b.day AS DT_SK, b.cust AS CUST_SK, b.nr AS INV_NO,
       sum(l.AMT) AS TOT_AMT
FROM bill b JOIN mart.F_INV_LN l ON l.INV_NO = b.nr
GROUP BY ALL;

-- Some pay at once, some in two parts, some in part only, and some not yet.
-- One payment in nine is taken back by the bank and then made again.
CREATE TEMP TABLE pays AS
SELECT i.INV_NO AS nr, b.dk, b.dt, i.TOT_AMT AS total,
       (b.dk * 2 + quarter(b.dt) + year(b.dt)) % 9 AS way
FROM mart.F_INV i JOIN bill b ON b.nr = i.INV_NO;

INSERT INTO mart.F_PMT BY NAME
SELECT h.day AS DT_SK, h.cust AS CUST_SK,
       'P' || substr(p.nr, 2) || '-' || p.part AS PMT_NO, p.nr AS INV_NO,
       p.amount AS AMT
FROM (
    SELECT nr, dk, 1 AS part, dt + 9 AS at, total AS amount
    FROM pays WHERE way IN (0, 1, 2, 3)
    UNION ALL
    SELECT nr, dk, 1, dt + 12, round(total * 0.5, 2) FROM pays WHERE way IN (4, 5)
    UNION ALL
    SELECT nr, dk, 2, dt + 40, total - round(total * 0.5, 2)
    FROM pays WHERE way IN (4, 5)
    UNION ALL
    SELECT nr, dk, 1, dt + 15, round(total * 0.4, 2) FROM pays WHERE way = 6
    UNION ALL
    SELECT nr, dk, part, dt + 10 * part, CASE part WHEN 2 THEN -total ELSE total END
    FROM pays CROSS JOIN (VALUES (1), (2), (3)) n(part) WHERE way = 7
) p JOIN held h ON h.dk = p.dk AND h.dt = p.at;

INSERT INTO mart.F_OUTG_CONN BY NAME
SELECT CAST(strftime(o.dt, '%Y%m%d') AS INTEGER) AS DT_SK, c.conn AS CONN_SK,
       o.nr AS OUTG_NO, o.minutes - c.conn % 4 * 5 AS DUR
FROM (VALUES
    ('O-401', DATE '2024-03-14', 'North', 90), ('O-402', DATE '2024-10-02', 'South', 45),
    ('O-501', DATE '2025-01-18', 'North', 120), ('O-502', DATE '2025-02-03', 'Harbour', 60),
    ('O-503', DATE '2025-04-22', 'Harbour', 30), ('O-504', DATE '2025-06-09', 'South', 75),
    ('O-505', DATE '2025-08-27', 'North', 150), ('O-506', DATE '2025-09-30', 'Harbour', 240),
    ('O-507', DATE '2025-11-11', 'South', 50)
) o(nr, dt, district, minutes)
JOIN has c ON c.district = o.district
WHERE c.commodity = 'E' AND (c.conn + day(o.dt)) % 4 <> 0;

INSERT INTO mart.F_OUTG BY NAME
SELECT min(x.DT_SK) AS DT_SK, max(v.cause) AS CAUS_SK, x.OUTG_NO,
       max(v.minutes) AS DUR, max(v.cost) AS CST_AMT
FROM mart.F_OUTG_CONN x JOIN (VALUES
    ('O-401', 2, 90, 5200), ('O-402', 1, 45, 1800), ('O-501', 2, 120, 7400),
    ('O-502', 3, 60, 900), ('O-503', 1, 30, 2100), ('O-504', 4, 75, 3600),
    ('O-505', 1, 150, 4800), ('O-506', 3, 240, 1500), ('O-507', 4, 50, 2750)
) v(nr, cause, minutes, cost) ON v.nr = x.OUTG_NO
GROUP BY x.OUTG_NO;

INSERT INTO mart.F_CALL BY NAME
SELECT h.day AS DT_SK, h.cust AS CUST_SK, 1 + (h.dk + n) % 3 AS CHAN_SK,
       printf('T%02d%03d-%02d', year(h.dt) % 100, dayofyear(h.dt), h.dk) AS CALL_NO,
       CASE n % 4 WHEN 0 THEN 'BIL' WHEN 1 THEN 'OUT' WHEN 2 THEN 'BIL'
                  ELSE CASE WHEN h.dk % 2 = 0 THEN 'MOV' ELSE 'OTH' END END AS TPC_CD,
       20 + (h.dk * 31 + n * 17) % 240 AS WT
FROM held h CROSS JOIN generate_series(0, 11) s(n)
WHERE h.dt = DATE '2024-02-09' + CAST(n * 61 + h.dk * 5 AS INTEGER)
  AND (h.dk + n) % 4 <> 3;

DROP TABLE has;
DROP TABLE held;
DROP TABLE bill;
DROP TABLE pays;
