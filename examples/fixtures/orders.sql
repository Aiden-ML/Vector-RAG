CREATE ROLE vector_example_read LOGIN PASSWORD 'vector-example-read';

CREATE TABLE public.orders (
    order_id text PRIMARY KEY,
    customer text NOT NULL,
    status text NOT NULL,
    amount_usd numeric(10, 2) NOT NULL,
    updated_at timestamptz NOT NULL
);

INSERT INTO public.orders VALUES
    ('SO-1042', 'Northwind Field Lab', 'awaiting_approval', 1200.00, '2026-12-01T12:00:00Z'),
    ('SO-1043', 'Harbor Pilot Team', 'shipped', 750.00, '2026-12-02T12:00:00Z'),
    ('SO-1044', 'Cedar Test Studio', 'cancelled', 350.00, '2026-12-03T12:00:00Z');

GRANT CONNECT ON DATABASE vector_orders TO vector_example_read;
GRANT USAGE ON SCHEMA public TO vector_example_read;
GRANT SELECT ON TABLE public.orders TO vector_example_read;
