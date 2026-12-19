BEGIN;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE hotel_complex TO hotel_app;
GRANT USAGE ON SCHEMA public TO hotel_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON
 buildings, room_categories, rooms, seasons, tariffs, guests, guest_documents,
 employees, bookings, room_tasks, services, app_users TO hotel_app;
GRANT SELECT, INSERT ON stays, invoices, provided_services, payments TO hotel_app;
GRANT UPDATE ON stays TO hotel_app;
GRANT SELECT ON audit_log, invoice_balances TO hotel_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO hotel_app;
REVOKE ALL ON FUNCTION audit_changes() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_changes() TO hotel_app;
COMMIT;
