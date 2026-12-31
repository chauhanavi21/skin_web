import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { performance } from 'node:perf_hooks';
import express from 'express';

const directory = mkdtempSync(join(tmpdir(), 'bloom-history-load-'));
process.env.ECOM_DATA_DIR = directory;
process.env.JWT_SECRET = 'bloom-history-load-fixture-only';
let db;
let server;

try {
  const database = await import('../src/db.js');
  const { signToken } = await import('../src/auth.js');
  const { default: ordersRouter } = await import('../src/routes/orders.js');
  db = database.db;
  const user = db.prepare("INSERT INTO users (name,email,password_hash) VALUES (?,?, 'synthetic')");
  const customer = Number(user.run('Synthetic Customer','customer@example.test').lastInsertRowid);
  const archive = Number(user.run('Synthetic Archive','archive@example.test').lastInsertRowid);
  const product = db.prepare(`INSERT INTO products (slug,name,brand,category,type,description,price_cents)
    VALUES ('sample-cleanser','Sample Cleanser','Bloom','skin','cleanser','Synthetic sample',1200)`).run().lastInsertRowid;
  const order = db.prepare(`INSERT INTO orders (user_id,subtotal_cents,shipping_cents,total_cents,ship_name,ship_address,ship_city,ship_zip)
    VALUES (?,1200,0,1200,'Synthetic Customer','1 Example Street','Example City','12345')`);
  const item = db.prepare(`INSERT INTO order_items (order_id,product_id,name,emoji,hue,price_cents,qty)
    VALUES (?,?,'Sample Cleanser','S',150,1200,1)`);
  const archiveOrders = 20_000;
  const customerOrders = 60;
  database.transaction(() => {
    for (let i = 0; i < archiveOrders + customerOrders; i++) {
      const { lastInsertRowid } = order.run(i < archiveOrders ? archive : customer);
      item.run(lastInsertRowid,product);
    }
  });
  console.log(db.prepare('EXPLAIN QUERY PLAN SELECT * FROM order_items WHERE order_id=? ORDER BY id').all(1).map(({ detail }) => detail).join(' / '));
  console.log(db.prepare('EXPLAIN QUERY PLAN SELECT id FROM orders WHERE user_id=? ORDER BY id DESC').all(customer).map(({ detail }) => detail).join(' / '));

  server = express().use('/api/orders', ordersRouter).listen(0,'127.0.0.1');
  await once(server,'listening');
  const url = `http://127.0.0.1:${server.address().port}/api/orders`;
  const headers = { Authorization: `Bearer ${signToken({ id:customer })}` };
  async function read() {
    const started = performance.now();
    const response = await fetch(url, { headers, signal: AbortSignal.timeout(10_000) });
    assert.equal(response.status,200);
    const orders = await response.json();
    assert.equal(orders.length,customerOrders);
    assert.equal(orders[0].id,archiveOrders + customerOrders);
    assert.equal(orders.at(-1).id,archiveOrders + 1);
    assert.ok(orders.every(({ items }) => items.length === 1 && items[0].name === 'Sample Cleanser'));
    return performance.now() - started;
  }
  for (let i = 0; i < 4; i++) await read();
  const latencies = [];
  const started = performance.now();
  const workers = Array.from({ length:4 }, async () => {
    for (let i = 0; i < 8; i++) latencies.push(await read());
  });
  const outcomes = await Promise.allSettled(workers);
  const failed = outcomes.find((outcome) => outcome.status === 'rejected');
  if (failed) throw failed.reason;
  const throughput = latencies.length * 1000 / (performance.now() - started);
  latencies.sort((a,b) => a - b);
  console.log(`32 successful requests at 4 concurrent clients, p95 ${latencies[30].toFixed(2)} ms, ${throughput.toFixed(1)} requests/s`);
} finally {
  if (server?.listening) await new Promise((done,reject) => server.close((error) => error ? reject(error) : done()));
  db?.close();
  assert.equal(dirname(resolve(directory)),resolve(tmpdir()));
  rmSync(directory,{ recursive:true,force:true });
}
