"""Validate an actual renderer checkpoint through the native restorer."""
import base64
import json
import struct
import subprocess
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import room_fabric
import world


class QuiltHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        code = """
import {Group} from 'three';
import catalog from './web/objects.json' with {type:'json'};
import {H,quiltController} from './web/room_fabric.js';
const pivot=new Group();
pivot.position.fromArray(catalog.quilt.center);
const c=quiltController(pivot,catalog,new Map([['quilt',{pivot}]]));
c.update({textiles:{},roomRevision:'sample'},null,true,0);
console.log(JSON.stringify(c.read()));
"""
        raw = subprocess.check_output(['node', '--input-type=module', '-e', code],
                                      cwd=Path(__file__).resolve().parents[1])
        cls.packet = json.loads(raw)
        cls.size = len(raw)

    def test_receive_restore_and_reject_bad_geometry(self):
        self.assertLess(self.size, 65536)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'room.db'
            w = world.World(path, now=100, silk=True)
            try:
                q = deepcopy(self.packet)
                q.update(revision=w.s['roomRevision'])
                self.assertTrue(room_fabric.receive(w, q))
                self.assertTrue(room_fabric.observe(w.s)['mechanics']['checked'])
                with w.db:
                    w.persist()
            finally:
                w.db.close()
            w = world.World(path, now=101, silk=True)
            try:
                self.assertEqual(w.s['quiltSurface']['dynamics'], q['dynamics'])
                for kind in ('radius', 'position', 'interval', 'width', 'reaction', 'history'):
                    bad = deepcopy(q)
                    bad.update(seq=q['seq']+1, revision=w.s['roomRevision'])
                    d = bad['dynamics']
                    if kind == 'radius':
                        bad['gripOffset'] = [1, 0, 0]
                    if kind == 'position':
                        bad['positions'][0] += 4
                    if kind == 'interval':
                        d['stepSeconds'] = 0
                    if kind == 'width':
                        d['data'] = d['data'][:-4]
                    if kind == 'reaction':
                        bad['mechanics']['estimatedSupportN'] = float('nan')
                    if kind == 'history':
                        raw = bytearray(base64.b64decode(d['data']))
                        raw[-8:] = struct.pack('<d', float('inf'))
                        d['data'] = base64.b64encode(raw).decode()
                    self.assertFalse(room_fabric.receive(w, bad), kind)
                    self.assertEqual(w.s['quiltSurface']['seq'], q['seq'])
            finally:
                w.db.close()
