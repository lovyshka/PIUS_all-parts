CREATE TABLE warehouses(code TEXT PRIMARY KEY, hours INTEGER NOT NULL CHECK(hours>0));
CREATE TABLE users(id TEXT PRIMARY KEY, role TEXT CHECK(role IN ('sales','delivery','manager','store')), warehouse TEXT REFERENCES warehouses);
CREATE TABLE clients(id INTEGER PRIMARY KEY, name TEXT UNIQUE, region TEXT);
CREATE TABLE products(code TEXT PRIMARY KEY, name TEXT UNIQUE, category TEXT, unit TEXT, price INTEGER CHECK(price>0));
CREATE TABLE certificates(id TEXT PRIMARY KEY, valid_until INTEGER NOT NULL);
CREATE TABLE stock(warehouse TEXT REFERENCES warehouses, product TEXT REFERENCES products,
  quantity INTEGER NOT NULL CHECK(quantity>=0), lot TEXT UNIQUE NOT NULL, certificate TEXT REFERENCES certificates,
  PRIMARY KEY(warehouse,product));
CREATE TABLE settings(id INTEGER PRIMARY KEY CHECK(id=1), hours INTEGER CHECK(hours>0), amount INTEGER CHECK(amount>0));
CREATE TABLE requests(id INTEGER PRIMARY KEY, client INTEGER REFERENCES clients, author TEXT REFERENCES users,
  main TEXT REFERENCES warehouses, created INTEGER, due INTEGER, version INTEGER DEFAULT 1,
  plan TEXT NOT NULL, shortage TEXT, confirmed INTEGER, CHECK(due>created AND due<=created+86400));
CREATE TABLE items(request INTEGER REFERENCES requests, product TEXT REFERENCES products,
  qty INTEGER CHECK(qty>0), price INTEGER, PRIMARY KEY(request,product));
CREATE TABLE orders(id INTEGER PRIMARY KEY REFERENCES requests, amount INTEGER CHECK(amount>0), priority INTEGER CHECK(priority BETWEEN 1 AND 3));
CREATE TABLE refusals(request INTEGER, product TEXT, qty INTEGER CHECK(qty>0),
  PRIMARY KEY(request,product), FOREIGN KEY(request,product) REFERENCES items);
CREATE TABLE jobs(id INTEGER PRIMARY KEY, sale INTEGER REFERENCES orders, warehouse TEXT REFERENCES warehouses,
  accepted INTEGER, shipped INTEGER, UNIQUE(sale,warehouse), CHECK(shipped IS NULL OR accepted IS NOT NULL));
CREATE TABLE reserves(job INTEGER REFERENCES jobs, lot TEXT REFERENCES stock(lot), qty INTEGER CHECK(qty>0), PRIMARY KEY(job,lot));
CREATE TABLE documents(job INTEGER REFERENCES jobs, kind TEXT, body TEXT, PRIMARY KEY(job,kind));
CREATE TABLE messages(request INTEGER REFERENCES requests, recipient TEXT, body TEXT, PRIMARY KEY(request,recipient));
CREATE TABLE events(id INTEGER PRIMARY KEY, at INTEGER, actor TEXT REFERENCES users, area TEXT, detail TEXT);
CREATE VIEW available AS
 SELECT s.*, s.quantity-COALESCE((SELECT SUM(r.qty) FROM reserves r JOIN jobs j ON j.id=r.job
 WHERE r.lot=s.lot AND j.shipped IS NULL),0) AS free FROM stock s;
CREATE VIEW sales AS
 SELECT j.sale,j.shipped,j.warehouse,p.name product,p.category,p.unit,r.qty,r.qty*i.price AS total,
 c.id client_id,c.name client,c.region FROM jobs j JOIN reserves r ON r.job=j.id
 JOIN stock s ON s.lot=r.lot JOIN products p ON p.code=s.product JOIN items i ON i.request=j.sale AND i.product=p.code
 JOIN requests a ON a.id=j.sale JOIN clients c ON c.id=a.client WHERE j.shipped IS NOT NULL;
