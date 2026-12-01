import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid
from urllib.parse import unquote

from tests.test_service_adapters import staged_manifest

module = Path(__file__).resolve().parents[1] / 'deploy/controller-authority/helper_mount.py'
spec = importlib.util.spec_from_file_location('helper_mount', module)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)

IMAGE = 'sha256:'+'a'*64


def enrollment(root, storage):
    config = root / 'config'
    config.mkdir()
    path = config / 'service.json'
    service = dict(authority_kind='controller', service_id='test-service', authority_id='1'*64,
                   worker_id='enrolled-worker', authority_home='/state/home', checkpoint_db='/state/checkpoint',
                   private_dir='/config', operator_private_value='hidden')
    path.write_text(json.dumps(service))
    path.chmod(0o640)
    bundle = root / 'bundle'
    bundle.mkdir(mode=0o700)
    manifest = staged_manifest(authority=dict(kind='controller', id='1'*64))
    for name, value in helper.prepare(service, manifest, {}, **storage).items():
        helper.private_write(str(bundle / name), helper.json_bytes(value))
    return path, bundle


class Engine:
    def __init__(self, folder, running):
        self.items = {'original':dict(Id='original', Name='/checkpoint', State={'Running':running}, Image=IMAGE,
                   Config=dict(Entrypoint=['python','-m','biomerte.service_daemon'],
                               Cmd=['--role','helper','--config','/config/service.json'],
                               Env=['SSL_CERT_FILE=/config/ca.pem'], Labels={'site':'enrolled'}),
                   HostConfig=dict(Binds=[str(folder)+':/config:ro'], NetworkMode='primary',
                                   RestartPolicy={'Name':'always' if running else 'no', 'MaximumRetryCount':0},
                                   PortBindings={'8872/tcp':[{'HostIp':'127.0.0.1','HostPort':'8872'}]}),
                   NetworkSettings=dict(Networks={'primary':{'Aliases':['stable']}, 'peer':{'Aliases':['state']}}),
                   Mounts=[dict(Type='bind', Source=str(folder), Destination='/config', RW=False)])}
        self.events = []
        self.fail_start = False

    def inspect(self, key):
        return copy.deepcopy(next((v for v in self.items.values() if key in (v['Id'],v['Name'][1:])),None))

    def image(self, key):
        return {'Id':key}

    def request(self, method, path, body=None):
        self.events.append((method,path,body))
        if '/volumes/' in path:
            return {'Name':path.rsplit('/',1)[1]}
        if '/networks/' in path:
            return {}
        key = path[len(helper.API+'containers/'):]
        if key.startswith('create?'):
            mount = body['HostConfig']['Mounts'][-1]
            m = dict(Type=mount['Type'],Destination=mount['Target'],RW=not mount['ReadOnly'],
                     Name=mount['Source'],Source=mount['Source'])
            c = copy.deepcopy(self.items['original'])
            c.update(Id='new',Name='/'+key.split('=')[1],State={'Running':False},Image=body['Image'],
                     Config=body,HostConfig=body['HostConfig'],Mounts=c['Mounts']+[m])
            self.items['new'] = c
            return {'Id':'new'}
        key, _, action = key.partition('/')
        if method == 'DELETE':
            self.items.pop(key.split('?')[0])
            return
        c = self.items[key]
        if action.startswith('rename?'):
            c['Name'] = '/'+unquote(action.split('=')[1])
        elif action == 'update':
            c['HostConfig']['RestartPolicy'] = body['RestartPolicy']
        elif action.startswith('stop'):
            c['State']['Running'] = False
        elif action == 'start':
            if self.fail_start and key == 'new':
                raise RuntimeError('private failure detail')
            c['State']['Running'] = True
        else:
            raise AssertionError(action)


class HelperMount(unittest.TestCase):
    def fixture(self, running=True, volume=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = root / 'standby'
        store.mkdir(mode=0o700)
        path, bundle = enrollment(root, dict(volume='standby-data') if volume else dict(source=str(store)))
        return path, bundle, Engine(path.parent, running)

    def test_stage_apply_and_rollback_retain_scope_networks_ports_tls_and_stop_hold(self):
        for running, volume in [(False,False),(True,True)]:
            with self.subTest(running=running,volume=volume):
                path, bundle, engine = self.fixture(running, volume)
                original = path.read_bytes()
                for _ in range(2):
                    result = helper.operate(engine,'stage',bundle,'checkpoint')
                    self.assertEqual(result['phase'],'staged')
                    self.assertNotIn('hidden',json.dumps(result))
                self.assertEqual(engine.inspect('checkpoint')['Id'],'original')
                self.assertEqual(path.read_bytes(),original)
                new = engine.inspect('new')
                self.assertFalse(new['State']['Running'])
                self.assertEqual(new['Config']['NetworkingConfig']['EndpointsConfig'],{'primary':{'Aliases':['stable']}})
                for key in ('PortBindings','Binds','RestartPolicy'):
                    self.assertEqual(new['HostConfig'][key],engine.inspect('original')['HostConfig'][key])
                self.assertIn('SSL_CERT_FILE=/config/ca.pem',new['Config']['Env'])
                for _ in range(2):
                    self.assertEqual(helper.operate(engine,'apply',bundle,'checkpoint')['phase'],'applied')
                self.assertEqual(path.stat().st_mode & 0o777,0o640)
                self.assertEqual(json.loads(path.read_bytes())['controller_standby_root'],helper.TARGET)
                self.assertTrue(any(p.endswith('networks/peer/connect') for _,p,_ in engine.events))
                self.assertEqual(engine.inspect('checkpoint')['State']['Running'],running)
                self.assertFalse(engine.inspect('original')['State']['Running'])
                self.assertEqual(engine.inspect('original')['HostConfig']['RestartPolicy']['Name'],'no')
                for _ in range(2):
                    self.assertEqual(helper.operate(engine,'rollback',bundle,'checkpoint')['phase'],'rolled_back')
                self.assertEqual(path.read_bytes(),original)
                self.assertEqual(engine.inspect('checkpoint')['Id'],'original')
                self.assertEqual(engine.inspect('original')['State']['Running'],running)
                self.assertEqual(any(p.endswith('/start') for _,p,_ in engine.events),running)

    def test_rollback_keeps_a_newer_deliberate_stop_and_restart_hold(self):
        _,bundle,engine = self.fixture()
        helper.operate(engine,'stage',bundle,'checkpoint')
        helper.operate(engine,'apply',bundle,'checkpoint')
        engine.items['new']['State']['Running'] = False
        engine.items['new']['HostConfig']['RestartPolicy'] = {'Name':'no','MaximumRetryCount':0}
        helper.operate(engine,'rollback',bundle,'checkpoint')
        self.assertEqual(engine.inspect('checkpoint')['Id'],'original')
        self.assertFalse(engine.inspect('original')['State']['Running'])
        self.assertEqual(engine.inspect('original')['HostConfig']['RestartPolicy']['Name'],'no')

    def test_rollback_recovers_interruption_between_the_two_renames(self):
        path,bundle,engine = self.fixture()
        original = path.read_bytes()
        helper.operate(engine,'stage',bundle,'checkpoint')
        rec = json.loads((bundle / helper.JOURNAL).read_bytes())
        rec['phase'] = 'applying'
        helper.saved(bundle,rec)
        engine.items['original'].update(Name='/'+rec['backup'],State={'Running':False})
        path.write_bytes((bundle / 'service.json').read_bytes())
        helper.operate(engine,'rollback',bundle,'checkpoint')
        self.assertIsNone(engine.inspect('new'))
        self.assertEqual(engine.inspect('checkpoint')['Id'],'original')
        self.assertTrue(engine.inspect('original')['State']['Running'])
        self.assertEqual(path.read_bytes(),original)

    def test_failed_start_rolls_back_and_preserves_original(self):
        path,bundle,engine = self.fixture()
        before = path.read_bytes()
        helper.operate(engine,'stage',bundle,'checkpoint')
        engine.fail_start = True
        with self.assertRaisesRegex(RuntimeError,'original was restored'):
            helper.operate(engine,'apply',bundle,'checkpoint')
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(engine.inspect('checkpoint')['Id'],'original')
        self.assertTrue(engine.inspect('original')['State']['Running'])
        self.assertIsNone(engine.inspect('new'))

    def test_config_or_running_state_drift_and_foreign_containers_are_refused(self):
        path,bundle,engine = self.fixture()
        helper.operate(engine,'stage',bundle,'checkpoint')
        engine.items['original']['State']['Running'] = False
        with self.assertRaisesRegex(RuntimeError,'changed after staging'):
            helper.operate(engine,'apply',bundle,'checkpoint')
        engine.items['original']['State']['Running'] = True
        engine.items['original']['HostConfig']['Binds'].append('/added:/operator:ro')
        with self.assertRaisesRegex(RuntimeError,'changed after staging'):
            helper.operate(engine,'apply',bundle,'checkpoint')
        engine.items['original']['HostConfig']['Binds'].pop()
        path.write_text('independent edit')
        with self.assertRaisesRegex(RuntimeError,'changed after staging'):
            helper.operate(engine,'apply',bundle,'checkpoint')
        engine.items['new']['Config']['Labels'][helper.MARKER] = 'another-transaction'
        with self.assertRaisesRegex(RuntimeError,'identity changed'):
            helper.operate(engine,'rollback',bundle,'checkpoint')
        self.assertTrue(engine.inspect('checkpoint')['State']['Running'])
        self.assertEqual(path.read_text(),'independent edit')

    def test_rejects_foreign_scope_or_unpaired_mount_before_creating_a_candidate(self):
        for kind in ('worker','authority','mount','role'):
            with self.subTest(kind=kind):
                path,bundle,engine = self.fixture()
                name = 'helper-mount.json' if kind=='mount' else 'service.json'
                stage = bundle / name
                values = json.loads(stage.read_bytes())
                if kind=='role': engine.items['original']['Config']['Cmd'][1] = 'authority'
                elif kind=='mount': values['Source'] = 'other-volume'
                else: values[kind+'_id'] = 'foreign'
                stage.write_text(json.dumps(values))
                with self.assertRaises(ValueError):
                    helper.operate(engine,'stage',bundle,'checkpoint')
                self.assertFalse(engine.events)


@unittest.skipUnless(os.environ.get('BIOME_TEST_LEASE_IMAGE'),'requires a disposable Docker engine and image')
class RealDockerHelperMount(unittest.TestCase):
    def test_preserves_native_state_and_shared_store_on_real_engine(self):
        base = os.environ['BIOME_TEST_LEASE_IMAGE']
        token = 'standby-'+uuid.uuid4().hex[:12]
        engine = helper.selected_engine('docker')
        def docker(*args):
            return subprocess.check_output(['docker',*args],stderr=subprocess.DEVNULL,text=True).strip()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path,bundle = enrollment(root,dict(volume=token+'-data'))
            before = path.read_bytes()
            pkg = root / 'fixture' / 'biomerte'
            pkg.mkdir(parents=True)
            (pkg/'__init__.py').touch()
            (pkg/'service_daemon.py').write_text('import time; time.sleep(240)\n')
            volume = docker('volume','create',token+'-data')
            self.addCleanup(docker,'volume','rm',volume)
            networks = [docker('network','create',token+'-'+part) for part in ('primary','peer')]
            for n in networks:
                self.addCleanup(docker,'network','rm',n)
            original = docker('run','-d','--name',token,'--network',networks[0],'--network-alias','stable-primary',
                              '--restart','unless-stopped','-p','127.0.0.1::8872','-e','SSL_CERT_FILE=/config/ca.pem',
                              '-v',str(path.parent)+':/config:ro','-v',str(pkg.parent)+':/fixture:ro',
                              '-e','PYTHONPATH=/fixture',base,'python','-m','biomerte.service_daemon',
                              '--role','helper','--config','/config/service.json')
            self.addCleanup(lambda: subprocess.run(['docker','rm','-fv',original],capture_output=True))
            docker('network','connect','--alias','peer-helper',networks[1],original)
            prev = engine.inspect(original)
            helper.operate(engine,'stage',bundle,token)
            rec=json.loads((bundle/helper.JOURNAL).read_bytes())
            self.addCleanup(lambda: subprocess.run(['docker','rm','-fv',rec['candidate']],capture_output=True))
            self.assertTrue(engine.inspect(original)['State']['Running'])
            self.assertFalse(engine.inspect(rec['candidate'])['State']['Running'])
            helper.operate(engine,'apply',bundle,token)
            now=engine.inspect(token)
            self.assertEqual(now['NetworkSettings']['Ports'],prev['NetworkSettings']['Ports'])
            self.assertTrue(any('peer-helper' in (n.get('Aliases') or []) for n in now['NetworkSettings']['Networks'].values()))
            self.assertIn('SSL_CERT_FILE=/config/ca.pem',now['Config']['Env'])
            docker('exec',token,'sh','-c','echo shared > /controller-standby/proof')
            self.assertEqual(docker('run','--rm','-v',volume+':/proof:ro',base,'cat','/proof/proof'),'shared')
            helper.operate(engine,'rollback',bundle,token)
            self.assertEqual(engine.inspect(token)['Id'],original)
            self.assertEqual(path.read_bytes(),before)
            self.assertTrue(engine.inspect(token)['State']['Running'])
