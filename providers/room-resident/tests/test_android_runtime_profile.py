import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from benchmarks import android_runtime_profile as profile


class RuntimeProfile(unittest.TestCase):
    def test_guest_keeps_only_resource_and_identity_fields(self):
        raw="""====:sdk
35
====:cores
2
====:cpu
  23% 12/org.example.app: 12% user + 11% kernel
  2.5% 13/org.example.app:helper: 2.5% user
  18% 14/org.example.app2: 18% kernel
42% TOTAL: 20% user
====:ps
12 4096 org.example.app
13 2048 org.example.app:helper
14 3000 org.example.app2
====:events
1798506000.123  2  2 I am_anr  : [0,12,org.example.app
1798506010.123  2  2 I am_crash: [0,14,org.example.app2
====:windows
mCurrentFocus=Window{a u0 android/
mFocusedApp=ActivityRecord{x u0 org.example.app/
cur=720x1280
mRotation=ROTATION_90
====:mem
MemAvailable:     11223 kB
====:cpuPressure
some avg10=12.25 avg60=3.77
====:org.example.app
versionName=2.3.4
versionCode=42
unrelated secret content
"""
        result=profile.guest(raw,['org.example.app'])
        self.assertEqual((result['focus'],result['focusedApp']),('android','org.example.app'))
        self.assertEqual((result['display'],result['rotation']),('720x1280',90))
        self.assertEqual(result['cpuPressure'],dict(some=12.25))
        self.assertEqual(result['memKiB']['MemAvailable'],11223)
        app=result['packages']['org.example.app']
        self.assertEqual((app['rssKiB'],app['cpuPct'],app['versionCode']),(6144,25.5,42))
        self.assertEqual(app['events'],[dict(epoch=1798506000.123,event='am_anr')])
        self.assertNotIn('secret',json.dumps(result))

    def test_process_paths_hidden_and_generic_workers_require_identification(self):
        rows='  12 74.5 5000 /private/qemu-system-aarch64\n13 1 200 /Apps/LM Studio\n14 17 300 node\n15 1 25 python'
        workers=profile.workloads(rows,[14])
        self.assertEqual([p['role'] for p in workers],['emulator','llm','solver'])
        self.assertNotIn('private',json.dumps(workers))

    def test_read_only_offline_and_package_validation(self):
        with self.assertRaises(ValueError):profile.guest_script(['org.example; input tap 0 0'])
        args=SimpleNamespace(adb='adb',serial='emulator-5580',package=['org.example'])
        with patch.object(profile,'read',return_value=None) as read,patch.object(profile,'host',return_value={}):
            result=profile.sample(args)
            read.assert_called_once_with('adb','-s','emulator-5580','shell','getprop sys.boot_completed',timeout=4)
            self.assertFalse(result['guestReady'])
            self.assertNotIn('guest',result)
