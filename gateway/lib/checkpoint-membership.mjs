// A page owns its physical packs independently of the roots sharing the page.
// D1 batches serialize establishing those pins with collector retirement.
export const membershipSchema = [
  `CREATE TABLE IF NOT EXISTS checkpoint_archive_pages (
    ns TEXT NOT NULL,id TEXT NOT NULL,bucket INTEGER NOT NULL,members TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0,created INTEGER NOT NULL,PRIMARY KEY(ns,id))`,
  'CREATE INDEX IF NOT EXISTS checkpoint_archive_page_gc ON checkpoint_archive_pages(ns,uses,created)',
  `CREATE TABLE IF NOT EXISTS checkpoint_archive_page_packs (
    ns TEXT NOT NULL,page TEXT NOT NULL,pack TEXT NOT NULL,PRIMARY KEY(ns,page,pack))`,
  'CREATE INDEX IF NOT EXISTS checkpoint_archive_page_pack_lookup ON checkpoint_archive_page_packs(pack)',
  `CREATE TABLE IF NOT EXISTS checkpoint_archive_root_pages (
    ns TEXT NOT NULL,seq INTEGER NOT NULL,root TEXT NOT NULL,bucket INTEGER NOT NULL,page TEXT NOT NULL,
    PRIMARY KEY(ns,seq,root,bucket))`,
  `CREATE TABLE IF NOT EXISTS checkpoint_archive_compact_roots (
    ns TEXT NOT NULL,seq INTEGER NOT NULL,digest TEXT NOT NULL,membership TEXT NOT NULL,
    PRIMARY KEY(ns,seq,digest))`,
  `CREATE TRIGGER IF NOT EXISTS checkpoint_archive_pin_page AFTER INSERT ON checkpoint_archive_root_pages
   BEGIN UPDATE checkpoint_archive_pages SET uses=uses+1 WHERE ns=NEW.ns AND id=NEW.page; END`,
  `CREATE TRIGGER IF NOT EXISTS checkpoint_archive_unpin_page AFTER DELETE ON checkpoint_archive_root_pages
   BEGIN UPDATE checkpoint_archive_pages SET uses=uses-1 WHERE ns=OLD.ns AND id=OLD.page; END`,
  `CREATE TRIGGER IF NOT EXISTS checkpoint_archive_remove_root_pages AFTER DELETE ON checkpoint_archive_roots
   BEGIN DELETE FROM checkpoint_archive_root_pages WHERE ns=OLD.ns AND seq=OLD.seq AND root=OLD.digest;
    DELETE FROM checkpoint_archive_compact_roots WHERE ns=OLD.ns AND seq=OLD.seq AND digest=OLD.digest; END`,
  `CREATE TRIGGER IF NOT EXISTS checkpoint_archive_remove_page_packs AFTER DELETE ON checkpoint_archive_pages
   BEGIN DELETE FROM checkpoint_archive_page_packs WHERE ns=OLD.ns AND page=OLD.id; END`,
  // An in-flight collector from the previous Worker can still run after rollout.
  `CREATE TRIGGER IF NOT EXISTS checkpoint_archive_protect_pinned_pack BEFORE UPDATE OF retiring ON checkpoint_archive_packs
   WHEN NEW.retiring=1 AND EXISTS(SELECT 1 FROM checkpoint_archive_page_packs WHERE pack=OLD.key)
   BEGIN SELECT RAISE(IGNORE); END`
];

const statement = (db, sql, ...args) => db.prepare(sql).bind(...args);
const bucketOf = digest => Number.parseInt(digest.slice(0, 2), 16) >>> 2;
const encoder = new TextEncoder();

async function hash(value) {
  const bytes = await crypto.subtle.digest('SHA-256', encoder.encode(JSON.stringify(value)));
  return [...new Uint8Array(bytes)].map(byte => byte.toString(16).padStart(2, '0')).join('');
}

export async function membershipPages(unique) {
  const buckets = Array.from({length: 64}, () => []);
  for (const [digest, bytes] of unique) buckets[bucketOf(digest)].push([digest, bytes]);
  const pages = await Promise.all(buckets.flatMap((members, bucket) => {
    if (!members.length) return [];
    members.sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
    return [hash(members).then(id => ({bucket, id, members}))];
  }));
  const links = pages.map(({bucket, id}) => [bucket, id]);
  return {pages, links, hash: await hash(links)};
}

function sealedRoot(db, ns, ref) {
  return statement(db, `SELECT m.membership FROM checkpoint_archive_roots r
    LEFT JOIN checkpoint_archive_compact_roots m ON m.ns=r.ns AND m.seq=r.seq AND m.digest=r.digest
    WHERE r.ns=? AND r.seq=? AND r.digest=?`, ns, ref.sequence, ref.digest);
}

async function matchesSeal(db, ns, ref, unique, membership, previous) {
  if (!previous) return null;
  if (previous.membership != null) return previous.membership === membership.hash;
  // Compatibility with pre-page roots. Replays do not relabel or rewrite them.
  const compact = JSON.stringify([...unique]);
  const mismatch = await statement(db, `SELECT 1 AS mismatch WHERE
    (SELECT count(*) FROM checkpoint_archive_refs WHERE ns=? AND seq=? AND root=?)<>? OR EXISTS
    (SELECT 1 FROM json_each(?) j LEFT JOIN checkpoint_archive_refs r ON r.ns=? AND r.seq=? AND r.root=? AND r.digest=j.value->>0
     LEFT JOIN checkpoint_archive_blocks b ON b.ns=r.ns AND b.digest=r.digest AND b.bytes=j.value->>1 WHERE b.digest IS NULL)`,
    ns, ref.sequence, ref.digest, unique.size, compact, ns, ref.sequence, ref.digest).first();
  return !mismatch;
}

export async function previousSeal(db, ns, ref, unique, membership) {
  return matchesSeal(db, ns, ref, unique, membership, await sealedRoot(db, ns, ref).first());
}

function cachedPages(db, ns, links) {
  return statement(db, `SELECT id FROM checkpoint_archive_pages WHERE ns=?
    AND id IN (SELECT value->>1 FROM json_each(?))`, ns, JSON.stringify(links));
}

export async function reserveSeal(db, ns, ref, unique, membership, keys, witness, scope) {
  // Read admissibility and condition the staging write in the same D1 transaction.
  // A current-head retry is legal only for its original digest.
  const allowed = `NOT EXISTS (SELECT 1 FROM service_witness_heads WHERE witness=? AND service_id=?
    AND (scope_digest IS NOT ? OR sequence>? OR (sequence=? AND digest IS NOT ?)))`;
  const fence = [witness, ref.service_id, scope, ref.sequence, ref.sequence, ref.digest];
  // A replay must leave no staged objects, even if its exact legacy membership
  // has to be checked separately. A new seal reserves every pack before R2.
  const [admitted, prior, , cached] = await db.batch([
    statement(db, `SELECT ${allowed} AS allowed`, ...fence),
    sealedRoot(db, ns, ref),
    statement(db, `INSERT INTO checkpoint_archive_packs(key,ns,created)
      SELECT value,?,unixepoch() FROM json_each(?) WHERE ${allowed} AND NOT EXISTS
        (SELECT 1 FROM checkpoint_archive_roots WHERE ns=? AND seq=? AND digest=?)`,
      ns, JSON.stringify(keys), ...fence, ns, ref.sequence, ref.digest),
    cachedPages(db, ns, membership.links)
  ]);
  if (!admitted.results[0]?.allowed) throw Object.assign(new Error('Checkpoint scope changed or checkpoint is stale'), {status:409});
  return {matches: await matchesSeal(db, ns, ref, unique, membership, prior.results[0]),
    existing: new Set(cached.results.map(row => row.id))};
}

export async function establishMembership(db, ns, ref, rootKey, membership, existing, stagedBlocks = []) {
  const {pages, links} = membership;
  const fresh = pages.filter(page => !existing.has(page.id));
  const encodedLinks = JSON.stringify(links);
  const commands = [...stagedBlocks];
  if (fresh.length) {
    // SQL checks every new page against real, non-retiring packs. An incomplete
    // page is never inserted. Page creation and its pack pins are atomic.
    commands.push(statement(db, `INSERT OR IGNORE INTO checkpoint_archive_pages(ns,id,bucket,members,created)
      SELECT ?,j.value->>'$.id',j.value->>'$.bucket',j.value->'$.members',unixepoch()
      FROM json_each(?) j WHERE NOT EXISTS (
        SELECT 1 FROM json_each(j.value,'$.members') e LEFT JOIN checkpoint_archive_blocks b
        ON b.ns=? AND b.digest=e.value->>0 AND b.bytes=e.value->>1
        LEFT JOIN checkpoint_archive_packs p ON p.key=b.pack AND p.retiring=0 WHERE p.key IS NULL)`,
      ns, JSON.stringify(fresh), ns));
    // Expand each page first. Joining the namespace before its member digest
    // makes SQLite scan the historical block ledger for every fresh page.
    commands.push(statement(db, `INSERT OR IGNORE INTO checkpoint_archive_page_packs(ns,page,pack)
      SELECT p.ns,p.id,b.pack FROM checkpoint_archive_pages p
      CROSS JOIN json_each(p.members) e
      CROSS JOIN checkpoint_archive_blocks b ON b.ns=p.ns AND b.digest=e.value->>0
      WHERE p.ns=? AND p.id IN (SELECT value FROM json_each(?)) GROUP BY p.id,b.pack`,
      ns, JSON.stringify(fresh.map(page => page.id))));
  }
  const insertionIndex = commands.length;
  commands.push(statement(db, `INSERT OR IGNORE INTO checkpoint_archive_roots(ns,seq,digest,pack,created)
    SELECT ?,?,?,p.key,unixepoch() FROM checkpoint_archive_packs p WHERE p.key=? AND p.retiring=0 AND NOT EXISTS
    (SELECT 1 FROM json_each(?) j LEFT JOIN checkpoint_archive_pages m ON m.ns=? AND m.bucket=j.value->>0 AND m.id=j.value->>1
     WHERE m.id IS NULL)`, ns, ref.sequence, ref.digest, rootKey, encodedLinks, ns));
  // An idempotent competing sealer can win the root insert. Only its unique
  // staged R2 key may establish the root representation and increment page uses.
  commands.push(statement(db, `INSERT INTO checkpoint_archive_compact_roots(ns,seq,digest,membership)
    SELECT ns,seq,digest,? FROM checkpoint_archive_roots WHERE pack=?`, membership.hash, rootKey));
  commands.push(statement(db, `INSERT INTO checkpoint_archive_root_pages(ns,seq,root,bucket,page)
    SELECT r.ns,r.seq,r.digest,j.value->>0,j.value->>1 FROM checkpoint_archive_roots r,json_each(?) j WHERE r.pack=?`,
    encodedLinks, rootKey));
  const results = await db.batch(commands);
  if (results[insertionIndex].meta?.changes) return true;
  // Collection may remove an unpinned cached page during the upload. Retry
  // once with every page eligible for exact validation inside the transaction.
  if (existing.size) {
    const cached = await cachedPages(db, ns, links).all();
    const present = new Set(cached.results.map(row => row.id));
    if ([...existing].some(id => !present.has(id))) {
      return establishMembership(db, ns, ref, rootKey, membership, new Set(), stagedBlocks);
    }
  }
  return false;
}

export function collectUnusedPages(db, ns) {
  return statement(db, `DELETE FROM checkpoint_archive_pages WHERE rowid IN
    (SELECT rowid FROM checkpoint_archive_pages WHERE ns=? AND uses=0 LIMIT 256)`, ns);
}

export async function authorizedBlocks(db, ns, ref, wanted, compact) {
  if (!compact) {
    return statement(db, `SELECT b.digest,b.bytes,b.pack FROM checkpoint_archive_refs r JOIN checkpoint_archive_blocks b
      ON b.ns=r.ns AND b.digest=r.digest WHERE r.ns=? AND r.seq=? AND r.root=? AND r.digest IN (SELECT value FROM json_each(?))`,
      ns, ref.sequence, ref.digest, JSON.stringify(wanted)).all();
  }
  const request = wanted.map(digest => [bucketOf(digest), digest]);
  // Expand each requested bucket once. Correlating json_each(members) with
  // each requested digest would reparse a page up to 256 times.
  return statement(db, `WITH wanted(bucket,digest) AS MATERIALIZED
    (SELECT value->>0,value->>1 FROM json_each(?))
    SELECT b.digest,b.bytes,b.pack FROM checkpoint_archive_root_pages r
    JOIN checkpoint_archive_pages p ON p.ns=r.ns AND p.id=r.page, json_each(p.members) e
    JOIN wanted w ON w.bucket=r.bucket AND w.digest=e.value->>0
    JOIN checkpoint_archive_blocks b ON b.ns=r.ns AND b.digest=w.digest AND b.bytes=e.value->>1
    WHERE r.ns=? AND r.seq=? AND r.root=? AND r.bucket IN (SELECT bucket FROM wanted)`,
    JSON.stringify(request), ns, ref.sequence, ref.digest).all();
}
