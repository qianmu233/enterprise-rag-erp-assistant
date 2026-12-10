CREATE TABLE IF NOT EXISTS retail_dataset (
  id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  profile VARCHAR(12) NOT NULL,
  source_sha256 CHAR(64) NOT NULL,
  source_rows INT NOT NULL,
  raw_rows INT NOT NULL,
  valid_rows INT NOT NULL,
  duplicate_rows INT NOT NULL,
  line_rows INT NOT NULL,
  product_rows INT NOT NULL,
  order_rows INT NOT NULL,
  customer_rows INT NOT NULL,
  loaded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS retail_raw (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  source_row INT NOT NULL,
  invoice VARCHAR(32) COLLATE utf8mb4_bin,
  stock_code VARCHAR(32) COLLATE utf8mb4_bin,
  description VARCHAR(512),
  quantity INT,
  invoice_date DATETIME,
  unit_price DECIMAL(18,6),
  customer_code VARCHAR(32),
  country VARCHAR(80),
  disposition ENUM('valid', 'duplicate', 'invalid') NOT NULL,
  original JSON NOT NULL,
  PRIMARY KEY (dataset_id, source_row),
  FOREIGN KEY (dataset_id) REFERENCES retail_dataset(id)
);

CREATE TABLE IF NOT EXISTS retail_customer (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  code VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
  PRIMARY KEY (dataset_id, code),
  FOREIGN KEY (dataset_id) REFERENCES retail_dataset(id)
);

CREATE TABLE IF NOT EXISTS retail_product (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  sku VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
  name VARCHAR(512) NOT NULL,
  version INT NOT NULL DEFAULT 0,
  PRIMARY KEY (dataset_id, sku),
  FOREIGN KEY (dataset_id) REFERENCES retail_dataset(id)
);

CREATE TABLE IF NOT EXISTS retail_order (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  id INT NOT NULL,
  invoice VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
  order_date DATETIME NOT NULL,
  country VARCHAR(80) NOT NULL,
  customer_code VARCHAR(32) COLLATE utf8mb4_bin,
  cancelled BOOLEAN NOT NULL,
  PRIMARY KEY (dataset_id, id),
  UNIQUE (dataset_id, invoice),
  KEY retail_order_date (dataset_id, order_date, id),
  KEY retail_order_country_date (dataset_id, country, order_date, id),
  FOREIGN KEY (dataset_id) REFERENCES retail_dataset(id),
  FOREIGN KEY (dataset_id, customer_code) REFERENCES retail_customer(dataset_id, code)
);

CREATE TABLE IF NOT EXISTS retail_line (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  source_row INT NOT NULL,
  order_id INT NOT NULL,
  sku VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
  quantity INT NOT NULL,
  unit_price DECIMAL(18,6) NOT NULL,
  PRIMARY KEY (dataset_id, source_row),
  KEY retail_line_order (dataset_id, order_id, sku),
  KEY retail_line_sku (dataset_id, sku, order_id),
  FOREIGN KEY (dataset_id, source_row) REFERENCES retail_raw(dataset_id, source_row),
  FOREIGN KEY (dataset_id, order_id) REFERENCES retail_order(dataset_id, id),
  FOREIGN KEY (dataset_id, sku) REFERENCES retail_product(dataset_id, sku)
);

CREATE TABLE IF NOT EXISTS retail_warehouse (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  id INT NOT NULL,
  name VARCHAR(128) NOT NULL,
  PRIMARY KEY (dataset_id, id),
  FOREIGN KEY (dataset_id) REFERENCES retail_dataset(id)
);

CREATE TABLE IF NOT EXISTS retail_supplier (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  id INT NOT NULL,
  name VARCHAR(128) NOT NULL,
  PRIMARY KEY (dataset_id, id),
  FOREIGN KEY (dataset_id) REFERENCES retail_dataset(id)
);

CREATE TABLE IF NOT EXISTS retail_inventory (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  warehouse_id INT NOT NULL,
  sku VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
  on_hand INT NOT NULL CHECK (on_hand >= 0),
  reorder_point INT NOT NULL CHECK (reorder_point >= 0),
  version INT NOT NULL DEFAULT 0,
  PRIMARY KEY (dataset_id, warehouse_id, sku),
  FOREIGN KEY (dataset_id, warehouse_id) REFERENCES retail_warehouse(dataset_id, id),
  FOREIGN KEY (dataset_id, sku) REFERENCES retail_product(dataset_id, sku)
);

CREATE TABLE IF NOT EXISTS retail_purchase (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  id INT NOT NULL,
  warehouse_id INT NOT NULL,
  supplier_id INT NOT NULL,
  sku VARCHAR(32) COLLATE utf8mb4_bin NOT NULL,
  ordered_at DATE NOT NULL,
  quantity INT NOT NULL CHECK (quantity > 0),
  PRIMARY KEY (dataset_id, id),
  FOREIGN KEY (dataset_id, warehouse_id, sku) REFERENCES retail_inventory(dataset_id, warehouse_id, sku),
  FOREIGN KEY (dataset_id, supplier_id) REFERENCES retail_supplier(dataset_id, id)
);

CREATE TABLE IF NOT EXISTS retail_department (
  ent_code VARCHAR(64) NOT NULL,
  code VARCHAR(32) NOT NULL,
  name VARCHAR(128) NOT NULL,
  PRIMARY KEY (ent_code, code)
);

CREATE TABLE IF NOT EXISTS retail_account (
  username VARCHAR(64) COLLATE utf8mb4_bin PRIMARY KEY,
  password_hash VARCHAR(128) NOT NULL,
  ent_code VARCHAR(64) NOT NULL,
  user_id VARCHAR(64) NOT NULL,
  department VARCHAR(32) NOT NULL,
  role ENUM('ADMIN', 'EMPLOYEE', 'WAREHOUSE', 'FINANCE') NOT NULL,
  warehouse_id INT,
  active BOOLEAN NOT NULL DEFAULT TRUE,
  UNIQUE (ent_code, user_id),
  FOREIGN KEY (ent_code, department) REFERENCES retail_department(ent_code, code),
  CHECK ((role = 'WAREHOUSE' AND warehouse_id IS NOT NULL AND warehouse_id > 0)
      OR (role <> 'WAREHOUSE' AND warehouse_id IS NULL))
);

CREATE TABLE IF NOT EXISTS retail_audit (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  ent_code VARCHAR(64) NOT NULL,
  actor VARCHAR(64) NOT NULL,
  action VARCHAR(80) NOT NULL,
  outcome VARCHAR(24) NOT NULL,
  resource VARCHAR(120) NOT NULL,
  occurred_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  KEY retail_audit_tenant (ent_code, id)
);


CREATE TABLE IF NOT EXISTS retail_knowledge_acl (
  ent_code VARCHAR(64) NOT NULL,
  knowledge_base_id VARCHAR(64) NOT NULL,
  role ENUM('ADMIN', 'EMPLOYEE', 'WAREHOUSE', 'FINANCE') NOT NULL,
  PRIMARY KEY (ent_code, knowledge_base_id, role)
);

CREATE TABLE IF NOT EXISTS retail_sales_daily (
  dataset_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  sale_date DATE NOT NULL,
  net_units BIGINT NOT NULL,
  net_gbp DECIMAL(24,6) NOT NULL,
  invoice_count BIGINT NOT NULL,
  PRIMARY KEY (dataset_id, sale_date),
  FOREIGN KEY (dataset_id) REFERENCES retail_dataset(id)
);
