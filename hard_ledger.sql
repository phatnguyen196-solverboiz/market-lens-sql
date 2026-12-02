-- Small independent ledger with duplicate buyers, split tender, canceled orders,
-- one region with a zero-revenue quarter, and a missing calendar quarter.
INSERT INTO regions VALUES (1, 'South'), (2, 'North'), (3, 'Central');
INSERT INTO customers VALUES (1, 1), (2, 1), (3, 1), (4, 2), (5, 2), (6, 3);
INSERT INTO coupons VALUES (1, 'Welcome'), (2, 'Member');
INSERT INTO channels VALUES (1, 'Shop'), (2, 'Web'), (3, 'Mobile');
INSERT INTO categories VALUES (1, 'Paper'), (2, 'Textiles'), (3, 'Home');
INSERT INTO products VALUES (1, 1, 500), (2, 2, 700), (3, 3, 900);
INSERT INTO orders VALUES
    (1, 1, 1, 1, NULL, 'paid'),
    (2, 2, 1, 2, NULL, 'cancelled'),
    (3, 4, 1, 2, NULL, 'paid'),
    (4, 1, 2, 1, 1, 'paid'),
    (5, 1, 2, 1, 2, 'paid'),
    (6, 1, 2, 2, NULL, 'paid'),
    (7, 2, 2, 2, 1, 'paid'),
    (8, 3, 2, 2, NULL, 'paid'),
    (9, 4, 2, 1, 1, 'paid'),
    (10, 5, 2, 3, 2, 'paid'),
    (11, 6, 3, 3, NULL, 'paid'),
    (12, 2, 4, 2, NULL, 'paid');
INSERT INTO payments VALUES
    (1, 'Cash', 100), (2, 'Card', 9000), (3, 'Card', 0),
    (4, 'Card', 100), (4, 'Cash', 50), (5, 'Cash', 50),
    (6, 'Card', 200), (7, 'Card', 400), (8, 'Cash', 200),
    (9, 'Card', 700), (10, 'Cash', 80), (11, 'Card', 300), (12, 'Cash', 125);
INSERT INTO lines VALUES
    (1, 2, 1, 100), (2, 3, 6, 1500),
    (4, 1, 2, 25), (4, 1, 1, 30), (4, 2, 1, 70),
    (5, 1, 1, 50), (6, 2, 2, 100), (7, 2, 2, 200),
    (8, 1, 2, 100), (9, 1, 1, 700), (10, 3, 2, 40),
    (11, 2, 3, 100), (12, 1, 1, 125);
INSERT INTO returns VALUES (4, 10), (4, 15), (2, 400), (11, 50);
