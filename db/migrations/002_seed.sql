-- 002_seed.sql
-- Idempotent seed data across two manufacturing plants (plant_pune and plant_blr)

INSERT INTO machines (machine_id, plant_id, line_name, status, temperature_c, last_error) VALUES
    ('CNC-101', 'plant_pune', 'Assembly Line A', 'RUNNING', 64.50, NULL),
    ('CNC-102', 'plant_pune', 'Assembly Line B', 'FAULT', 91.20, 'Spindle bearing overheat — inspect coolant valve'),
    ('PRESS-201', 'plant_blr', 'Stamping Line 1', 'RUNNING', 58.10, NULL),
    ('WELD-202', 'plant_blr', 'Chassis Line 2', 'MAINTENANCE', 32.00, 'Scheduled calibration')
ON CONFLICT (machine_id) DO NOTHING;

INSERT INTO parts_inventory (part_sku, plant_id, part_name, available_qty, reorder_point, unit_cost_usd) VALUES
    ('PART-BRG-09', 'plant_pune', 'Ceramic Spindle Bearing', 4, 10, 145.00),
    ('PART-VLV-12', 'plant_pune', 'Hydraulic Coolant Valve', 28, 12, 85.50),
    ('PART-BRG-09', 'plant_blr', 'Ceramic Spindle Bearing', 35, 10, 145.00),
    ('PART-SNS-04', 'plant_blr', 'Optical Proximity Sensor', 6, 8, 62.00)
ON CONFLICT (part_sku, plant_id) DO NOTHING;

INSERT INTO purchase_orders (po_id, plant_id, part_sku, qty, total_cost_usd, status, idempotency_key) VALUES
    ('PO-1001', 'plant_pune', 'PART-VLV-12', 10, 855.00, 'APPROVED', 'seed-po-1001'),
    ('PO-2001', 'plant_blr', 'PART-SNS-04', 15, 930.00, 'PENDING', 'seed-po-2001')
ON CONFLICT (po_id) DO NOTHING;

INSERT INTO vendor_payouts (payout_id, po_id, plant_id, vendor_name, amount_usd, status, idempotency_key) VALUES
    ('PAY-1001', 'PO-1001', 'plant_pune', 'Precision Bearings Ltd.', 855.00, 'SETTLED', 'seed-pay-1001')
ON CONFLICT (payout_id) DO NOTHING;
