function atAuthority(row, authority) {
 const result = {...row, controller:authority};
 if (row.usage?.calls) result.usage = {...row.usage,
  calls:row.usage.calls.map(call => ({...call, controller:authority}))};
 return result;
}

// Logical owners expose their own signed cap.discover catalog, so a selected
// page needs only that existing read permission.
export function logicalCatalogPage(catalog, authority, args, defaultLimit) {
 const prefix = 'logical1.';
 let after = '', section = args.section ?? 'contracts', limit = args.limit ?? defaultLimit;
 if (args.cursor !== undefined) {
  let saved;
  try {
   if (!args.cursor.startsWith(prefix)) throw Error();
   saved = JSON.parse(atob(args.cursor.slice(prefix.length)));
  } catch { throw Error('Invalid logical authority discovery cursor'); }
  if (saved?.controller !== authority || typeof saved.after !== 'string' ||
      !['contracts','offers'].includes(saved.section) || args.section && args.section !== saved.section)
   throw Error('Invalid logical authority discovery cursor');
  after = saved.after; section = saved.section; limit = args.limit ?? saved.limit;
 }
 if (!['contracts','offers'].includes(section) || !Number.isSafeInteger(limit) || limit < 1)
  throw Error('Logical authority discovery requires contracts or offers and a positive limit');
 const rows = catalog[section];
 const remaining = rows.filter(row => row.id > after).sort((left, right) => left.id < right.id ? -1 : 1);
 const items = remaining.slice(0, limit).map(row => {
  const result = atAuthority(row, authority);
  if (section === 'contracts') result.implementations = row.implementations.map(item => atAuthority(item, authority));
  return result;
 });
 const next_cursor = remaining.length > items.length ? prefix + btoa(JSON.stringify({
  controller:authority, section, limit, after:items.at(-1).id})) : null;
 const page = {controller:authority, section, items, section_total:rows.length, next_cursor,
  complete:next_cursor === null, consistency:'live keyset; inventory may change between pages'};
 if (next_cursor) page.next_call = {operation:'discovery.page', controller:authority,
  arguments:{cursor:next_cursor}, request_id:'discovery-'+crypto.randomUUID()};
 return page;
}

// A migrated offer remains offline at the former issuer. Project the current
// issuer's row into the existing keyset page without re-enabling that copy.
export async function projectLogicalOffers(value, scopeForProvider, read) {
 const offers = value.offers ?? (value.section === 'offers' ? value.items : []);
 const contracts = value.contracts ?? (value.section === 'contracts' ? value.items : []);
 const rows = [...offers, ...contracts.flatMap(c => c.implementations ?? [])];
 const owners = new Map();
 for (const row of rows) {
  const owner = scopeForProvider(row.provider);
  if (owner) owners.set(row.provider, owner);
 }
 if (!owners.size) return value;
 const catalogs = new Map();
 await Promise.all([...new Set([...owners.values()].map(owner => owner.authority))].map(async authority => {
  try {
   const catalog = await read(authority);
   if (Array.isArray(catalog.offers) && Array.isArray(catalog.contracts))
    catalogs.set(authority, catalog);
  } catch {} // An unavailable owner never falls back to admission at the old issuer.
 }));
 function replace(row, implementation, contract) {
  const owner = owners.get(row.provider);
  if (!owner) return row;
  const catalog = catalogs.get(owner.authority);
  const source = implementation ? catalog?.contracts.find(c => c.id === contract)?.implementations : catalog?.offers;
  const live = source?.find(r => r.provider === row.provider && r.resource === row.resource
    && (implementation ? r.offer === row.offer : r.id === row.id && r.contract === row.contract));
  const result = live ? {...live} : {...row, state:'offline', availability_reason:
    catalog ? 'offer_absent_at_logical_authority' : 'logical_authority_unavailable',
    ...(implementation ? {admitted:false} : {})};
  return atAuthority(result, owner.authority);
 }
 const mappedOffers = offers.map(o => replace(o, false, o.contract));
 const mappedContracts = contracts.map(c => ({...c, implementations:
   (c.implementations ?? []).map(i => replace(i, true, c.id))}));
 if (value.section) return {...value, items:value.section === 'offers' ? mappedOffers : mappedContracts};
 return {...value, offers:mappedOffers, contracts:mappedContracts};
}
