// Loopback integration fixture for the production Worker handlers. SQLite and
// a filesystem bucket stand in for D1 and R2; both hold immutable test data.
import https from 'node:https';
import fs from 'node:fs/promises';
import path from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {sqliteD1} from '../../gateway/tests/sqlite-d1.mjs';
import {checkpointArchive} from '../../gateway/lib/checkpoint-archive.mjs';
import {durableWitness} from '../../gateway/lib/durable-witness.mjs';

const root = process.argv[2];
const fixture = JSON.parse(await fs.readFile(path.join(root, 'fixture.json'), 'utf8'));
const sql = new DatabaseSync(path.join(root, 'archive.db'));
const db = sqliteD1({exec: query => sql.exec(query), prepare: query => ({
  run: (...args) => {
    const result = sql.prepare(query).run(...args);
    return {...result, meta: {changes: result.changes}};
  },
  get: (...args) => sql.prepare(query).get(...args),
  all: (...args) => sql.prepare(query).all(...args)
})});
const filename = key => path.join(root, 'bucket', encodeURIComponent(key));
await fs.mkdir(path.join(root, 'bucket'));
const bucket = {
  async put(key, value) { await fs.writeFile(filename(key), value); return {key}; },
  async get(key) {
    try { const data = await fs.readFile(filename(key)); return {text: async () => data.toString()}; }
    catch (e) { if (e.code === 'ENOENT') return null; throw e; }
  },
  async delete(key) { await fs.rm(filename(key), {force: true}); }
};
const env = {...fixture.env, JOURNAL_ARCHIVE: bucket, DB: db};
const counts = {};
const server = https.createServer({cert: await fs.readFile(fixture.cert), key: await fs.readFile(fixture.key)},
  async (incoming, outgoing) => {
    try {
      const parts = [];
      for await (const part of incoming) parts.push(part);
      const request = new Request('https://127.0.0.1'+incoming.url,
        {method: incoming.method, headers: incoming.headers, body: Buffer.concat(parts)});
      const witness = incoming.url === '/internal/service-witness/v1';
      const response = witness ? await durableWitness(request, env) : await checkpointArchive(request, env);
      if (witness && response.ok && JSON.parse(Buffer.concat(parts)).operation === 'acquire') {
        // Start after the simulated initial grant quarantine; no lease overlaps.
        sql.prepare('UPDATE service_witness_leases SET ready_at=0 WHERE witness=?').run(env.DURABLE_WITNESS_ID);
      }
      if (!witness && response.ok) {
        const op = incoming.url.split('/').at(-1);
        counts[op] = (counts[op] ?? 0) + 1;
        await fs.writeFile(path.join(root, 'operations.json'), JSON.stringify(counts));
      }
      outgoing.writeHead(response.status, Object.fromEntries(response.headers));
      outgoing.end(Buffer.from(await response.arrayBuffer()));
    } catch (error) { outgoing.writeHead(500); outgoing.end(String(error)); }
  });
server.listen(0, '127.0.0.1', () => process.stdout.write(String(server.address().port)+'\n'));
