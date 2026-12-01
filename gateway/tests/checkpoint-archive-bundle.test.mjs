import test from 'node:test';
import assert from 'node:assert/strict';
import worker from '../dist/server/index.js';
import {block, fixture, root} from './checkpoint-archive-fixture.mjs';

test('production Worker bundle stores, seals and reads compact archive membership', async t => {
  const archive = await fixture(t, (request, env) => worker.fetch(request, env));
  const item = block('bundled archive content');
  const head = root(0, [item]);
  const wanted = {digests:[item.digest]};
  assert.deepEqual((await archive.ok('missing', head.checkpoint, wanted)).missing,[item.digest]);
  await archive.ok('put', head.checkpoint, {blocks:[item]});
  await archive.ok('seal', head.checkpoint, head.seal);
  await archive.commit(head.checkpoint);
  assert.deepEqual((await archive.ok('missing', head.checkpoint, wanted)).missing,[]);
  assert.equal((await archive.ok('root', head.checkpoint)).root,head.seal.root);
  assert.deepEqual((await archive.ok('blocks', head.checkpoint, wanted)).blocks,[item]);
  const changed=block('sparse bundled update'),next=root(1,[item,changed]);
  await archive.ok('seal-delta',next.checkpoint,{...next.seal,delta:[changed]});
  await archive.commit(next.checkpoint,head.checkpoint);
  assert.deepEqual((await archive.ok('blocks',next.checkpoint,{digests:[changed.digest]})).blocks,[changed]);
  await archive.ok('collect', next.checkpoint);
});
