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
  result.controller = owner.authority;
  if (result.usage?.calls) result.usage = {...result.usage,
    calls:result.usage.calls.map(call => ({...call,controller:owner.authority}))};
  return result;
 }
 const mappedOffers = offers.map(o => replace(o, false, o.contract));
 const mappedContracts = contracts.map(c => ({...c, implementations:
   (c.implementations ?? []).map(i => replace(i, true, c.id))}));
 if (value.section) return {...value, items:value.section === 'offers' ? mappedOffers : mappedContracts};
 return {...value, offers:mappedOffers, contracts:mappedContracts};
}
