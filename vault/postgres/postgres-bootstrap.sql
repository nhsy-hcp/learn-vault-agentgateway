-- PostgreSQL bootstrap for the orders MCP server. Runs once, on an empty data directory, via
-- 00-bootstrap.sh, which supplies the vault_admin bootstrap password from a Kubernetes Secret.
-- Vault rotates that password with database/rotate-root straight after configuration.
\set ON_ERROR_STOP on
\getenv vault_admin_password VAULT_ADMIN_PASSWORD

CREATE DATABASE orders;
REVOKE CONNECT ON DATABASE orders, postgres FROM PUBLIC;

-- Vault's login: not a superuser. CREATEROLE to mint users, pg_signal_backend to end their sessions.
CREATE ROLE vault_admin WITH LOGIN CREATEROLE PASSWORD :'vault_admin_password';
GRANT pg_signal_backend TO vault_admin;

-- Group role for the MCP server's dynamic users (NOLOGIN, owns nothing). PostgreSQL 16 needs
-- ADMIN OPTION before a CREATEROLE user can grant it.
CREATE ROLE mcp_orders NOLOGIN;
GRANT mcp_orders TO vault_admin WITH ADMIN OPTION;
GRANT CONNECT ON DATABASE orders TO mcp_orders, vault_admin;

\connect orders

CREATE SCHEMA orders;
CREATE TABLE orders.items (
  id serial PRIMARY KEY,
  customer text NOT NULL,
  status text NOT NULL CHECK (status IN ('pending', 'shipped', 'cancelled')),
  total_pence integer NOT NULL,
  cancelled_by text
);
INSERT INTO orders.items (customer, status, total_pence) VALUES
  ('acme-ltd', 'pending', 4200),
  ('globex', 'shipped', 1999),
  ('initech', 'pending', 750),
  ('umbrella', 'cancelled', 12000),
  ('hooli', 'pending', 2500),
  ('stark-industries', 'pending', 99000);

-- list_orders, get_order: SELECT. cancel_order: UPDATE of status and cancelled_by only.
GRANT USAGE ON SCHEMA orders TO mcp_orders;
GRANT SELECT ON orders.items TO mcp_orders;
GRANT UPDATE (status, cancelled_by) ON orders.items TO mcp_orders;

-- Another team's data in the same database. mcp_orders has no grant here: proves least privilege.
CREATE SCHEMA payments;
CREATE TABLE payments.card_tokens (
  id serial PRIMARY KEY,
  token text NOT NULL
);
INSERT INTO payments.card_tokens (token) VALUES ('CANARY_CARD_TOKEN_NEVER_LEAK');

-- The image needs POSTGRES_PASSWORD to initialise; afterwards the superuser has no password at all, so
-- it can only be used from inside the pod (kubectl exec, local trust), never over the network.
ALTER ROLE postgres PASSWORD NULL;
