import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

DEPLOY = pathlib.Path(__file__).resolve().parents[1] / 'deploy/docker-services'

def load(name):
    spec = importlib.util.spec_from_file_location(name, DEPLOY/(name+'.py'))
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value

upgrade = load('supervisor_upgrade')
install = load('install')


def incumbent():
    return {'Id':'a'*64,'Name':'/runner','Image':'sha256:old', 'State':{'Running':True},
            'Config':{'Env':['UNCHANGED=one','SITE=override','SSL_CERT_FILE=/config/controller-combined-ca-bundle.pem',
                             'MULTILINE=secret\n=value','EMPTY='], 'Hostname':'a'*12,
                      'Labels':{upgrade.OWNER:'pi','image.label':'old','operator.label':'keep'},
                      'Entrypoint':['python','/app/docker_services.py'],'ExposedPorts':{'443/tcp':{},'80/tcp':{}}},
            'HostConfig':{'Binds':['/config:/config:ro','/state:/state','/socket:/var/run/docker.sock'],
                          'RestartPolicy':{'Name':'unless-stopped'},'LogConfig':{'Type':'json-file','Config':{'max-file':'3'}},
                          'PortBindings':{'443/tcp':[{'HostIp':'127.0.0.1','HostPort':'9443'}],
                                          '80/tcp':[{'HostIp':'127.0.0.1','HostPort':''}]},'NetworkMode':'trusted'},
            'Mounts':[{'Type':'bind','Source':'/config','Destination':'/config'},
                      {'Type':'bind','Source':'/state','Destination':'/state'},
                      {'Type':'volume','Name':'generated-volume','Destination':'/cache','RW':True}],
            'NetworkSettings':{'Ports':{'80/tcp':[{'HostIp':'127.0.0.1','HostPort':'49160'}]},
                               'Networks':{'trusted':{'Aliases':['a'*12,'supervisor'],'IPAddress':'10.0.0.7'},
                                           'helper':{'Aliases':['stable-helper'],'IPAMConfig':{'IPv4Address':'10.0.1.2'}}}}}


def old_image():
    return {'Config':{'Env':['UNCHANGED=one','SITE=default','REMOVED=old'], 'Labels':{'image.label':'old'},
                      'ExposedPorts':{'80/tcp':{}}, 'Entrypoint':['python','/app/docker_services.py']}}


class UpgradeTests(unittest.TestCase):
    def test_preserves_operator_deltas_and_new_image_defaults(self):
        original = incumbent()
        desired, extra = upgrade.plan(original,old_image(),'sha256:new')
        self.assertEqual(set(desired['Env']), {'SITE=override','SSL_CERT_FILE=/config/controller-combined-ca-bundle.pem',
                                               'MULTILINE=secret\n=value','EMPTY=','REMOVED'})
        self.assertNotIn('Entrypoint',desired)
        self.assertNotIn('Hostname',desired)
        self.assertEqual({k:v for k,v in desired['Labels'].items() if k != upgrade.OVERRIDES},
                         {upgrade.OWNER:'pi','operator.label':'keep'})
        provenance = json.loads(desired['Labels'][upgrade.OVERRIDES])
        self.assertIn('SSL_CERT_FILE',provenance['env'])
        self.assertNotIn('secret',desired['Labels'][upgrade.OVERRIDES])
        self.assertEqual(desired['NetworkingConfig']['EndpointsConfig'], {'trusted':{'Aliases':['supervisor']}})
        self.assertEqual(extra,[('helper',{'Aliases':['stable-helper'],'IPAMConfig':{'IPv4Address':'10.0.1.2'}})])
        self.assertEqual(desired['HostConfig']['PortBindings']['80/tcp'][0]['HostPort'],'49160')
        self.assertEqual(desired['HostConfig']['PortBindings']['443/tcp'][0]['HostPort'],'9443')
        self.assertIn('generated-volume:/cache:rw',desired['HostConfig']['Binds'])
        self.assertEqual(original,incumbent())

    def test_site_override_survives_an_intermediate_image_with_the_same_default(self):
        original = incumbent()
        first, _ = upgrade.plan(original,old_image(),'sha256:intermediate')
        base = old_image()
        base['Config']['Env'] = ['UNCHANGED=one','SITE=override','SSL_CERT_FILE=/config/controller-combined-ca-bundle.pem']
        base['Config']['Labels']['operator.label'] = 'keep'
        original['Config']['Labels'].update(first['Labels'])
        update, _ = upgrade.plan(original,base,'sha256:next')
        self.assertIn('SITE=override',update['Env'])
        self.assertIn('SSL_CERT_FILE=/config/controller-combined-ca-bundle.pem',update['Env'])
        self.assertIn('REMOVED',update['Env'])
        self.assertEqual(update['Labels']['operator.label'],'keep')
        self.assertNotIn('UNCHANGED=one',update['Env'])

    def test_failed_start_restores_original_container_and_private_files(self):
        previous = incumbent()
        engine = Mock()
        engine.image.return_value = old_image()
        engine.inspect.side_effect = [previous,dict(previous,Name='/saved',State={'Running':False})]
        operations = []
        def request(method,path,*body):
            operations.append((method,path))
            if '/create?' in path: return {'Id':'new'}
            if path.endswith('/new/start'): raise RuntimeError('private configuration value')
        engine.request.side_effect = request
        update = Mock()
        with self.assertRaisesRegex(RuntimeError,'starting the replacement; original retained') as error:
            upgrade.replace(engine,'runner',previous,'sha256:new',update)
        self.assertNotIn('private configuration value',str(error.exception))
        self.assertIn(('DELETE','/v1.24/containers/new?force=1'),operations)
        self.assertEqual(operations[-2:], [('POST','/v1.24/containers/'+'a'*64+'/rename?name=runner'),
                                          ('POST','/v1.24/containers/'+'a'*64+'/start')])
        update.apply.assert_called_once_with()
        update.restore.assert_called_once_with()

    def test_rerun_recovers_interrupted_rename_and_restores_config(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            path = root/'runner.json'
            path.write_bytes(b'original private configuration')
            update = install.ConfigurationUpdate({str(path):b'replacement configuration'})
            journal = install.UpgradeJournal(folder,'runner')
            original = incumbent()
            journal.arm('runner','pi',original['Id'],True,'staging',update)
            journal.created('new')
            update.apply()
            original.update(Name='/previous',State={'Running':False})
            engine = Mock()
            candidate = dict(Id='new',Name='/runner',State={'Running':False},Config={'Labels':{upgrade.OWNER:'pi'}})
            engine.inspect.side_effect = lambda key: original if key == original['Id'] else candidate
            # A new installer process has no in-memory state from the interrupted run.
            with patch.dict(sys.modules,supervisor_upgrade=upgrade):
                install.UpgradeJournal(folder,'runner').recover(engine,'runner','pi')
            self.assertEqual(path.read_bytes(),b'original private configuration')
            self.assertFalse(pathlib.Path(journal.path).exists())
            self.assertEqual([c.args for c in engine.request.call_args_list], [
                ('DELETE','/v1.24/containers/new?force=1'),
                ('POST','/v1.24/containers/'+original['Id']+'/rename?name=runner'),
                ('POST','/v1.24/containers/'+original['Id']+'/start')])

    def test_rerun_finishes_interrupted_success_without_restarting_candidate(self):
        original = incumbent()
        candidate = dict(Id='new',Name='/runner',State={'Running':True},Config={'Labels':{upgrade.OWNER:'pi'}})
        engine = Mock()
        engine.inspect.side_effect = lambda key: original if key == original['Id'] else candidate
        update = Mock()
        upgrade.recover(engine,dict(name='runner',worker='pi',old=original['Id'],candidate='new',staging='staged',running=True),update)
        engine.request.assert_called_once_with('DELETE','/v1.24/containers/'+original['Id'])
        update.restore.assert_not_called()

    def test_reinstall_keeps_operator_configuration_key_and_extra_manifests(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            config, state = root/'config', root/'state'
            config.mkdir(); state.mkdir()
            (root/'node.json').write_text(json.dumps(dict(node='pi',stream_gateway_url='https://gateway.example',stream_router_secret='x'*32)))
            runner = dict(worker_id='pi',manifest_files=['/config/services/active.json'],bindings={'active':'value'},
                          request_timeout_s=19,docker_request_timeout_s=37,operator_setting='keep')
            (config/'runner.json').write_text(json.dumps(runner))
            (config/'coordinator.key').write_text('enrolled key')
            previous = incumbent()
            previous['Mounts'] = [dict(Type='bind',Source=str(path),Destination='/'+path.name) for path in (config,state)]
            argv = ['install','--controller-home',folder,'--config-dir',str(config),'--state-dir',str(state)]
            def replace(_engine,_name,_previous,_image,update,_journal): update.apply()
            with patch.dict(sys.modules,supervisor_upgrade=upgrade), patch.object(sys,'argv',argv), \
                    patch.object(install,'command',return_value='sha256:new'), patch.object(upgrade,'inspect_named',return_value=previous), \
                    patch.object(upgrade,'replace',side_effect=replace), patch.object(upgrade,'selected_engine'), \
                    contextlib.redirect_stdout(io.StringIO()):
                install.main()
            self.assertEqual(json.loads((config/'runner.json').read_text())['manifest_files'],runner['manifest_files'])
            for k,v in runner.items(): self.assertEqual(json.loads((config/'runner.json').read_text())[k],v)
            self.assertEqual((config/'coordinator.key').read_text(),'enrolled key')

@unittest.skipUnless(os.environ.get('BIOME_TEST_LEASE_IMAGE'), 'needs disposable Docker images')
class RealDockerUpgrade(unittest.TestCase):
    def test_running_supervisor_retains_tls_roots_aliases_ports_and_volume(self):
        import subprocess
        import uuid
        token = 'supervisor-test-'+uuid.uuid4().hex[:12]
        network, extra = token+'-net', token+'-helper'
        base = os.environ['BIOME_TEST_LEASE_IMAGE']
        def docker(*args, **kw):
            return subprocess.check_output(['docker']+list(args), stderr=subprocess.DEVNULL, **kw).decode().strip()
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            config = root/'config'
            config.mkdir()
            ca = config/'controller-combined-ca-bundle.pem'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(root/'ca.key'),
                            '-out',str(ca),'-days','1','-subj','/CN=Disposable supervisor CA'],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
            for rev in ('before','after'):
                spec = ('FROM %s\nENV INHERITED=%s OPERATOR=%s SSL_CERT_FILE=/image/roots\n'
                        'LABEL foo.image=%s\nCMD ["sleep","120"]\n') % (base,rev,rev,rev)
                docker('build','-q','-t',token+':'+rev,'-',input=spec.encode())
                self.addCleanup(docker,'image','rm','-f',token+':'+rev)
            for net in (network, extra):
                docker('network','create',net)
                self.addCleanup(docker,'network','rm',net)
            before = docker('run','-d','--name',token,'--label',upgrade.OWNER+'=fixture',
                            '--label','operator.label=retained','--network',network,'--network-alias','supervisor',
                            '-p','127.0.0.1::13456','-e','OPERATOR=retained','-e','SSL_CERT_FILE=/config/'+ca.name,
                            '-v',str(config)+':/config:ro',token+':before')
            self.addCleanup(docker,'rm','-fv',token)
            docker('network','connect','--alias','trusted-supervisor',extra,before)
            engine = upgrade.selected_engine('docker')
            original = engine.inspect(token)
            port = original['NetworkSettings']['Ports']['13456/tcp']
            def lease_volume(record):
                return next(m['Name'] for m in record['Mounts'] if m['Destination']=='/lease-tmp')
            original_volume = lease_volume(original)
            upgrade.replace(engine,token,original,docker('image','inspect','--format','{{.Id}}',token+':after'),
                            install.ConfigurationUpdate({}))
            current = engine.inspect(token)
            self.assertNotEqual(before,current['Id'])
            self.assertIsNone(engine.inspect(before))
            self.assertEqual(current['NetworkSettings']['Ports']['13456/tcp'],port)
            self.assertEqual(lease_volume(current),original_volume)
            self.assertIn('trusted-supervisor',current['NetworkSettings']['Networks'][extra]['Aliases'])
            self.assertIn('supervisor',current['NetworkSettings']['Networks'][network]['Aliases'])
            self.assertEqual(current['Config']['Labels']['foo.image'],'after')
            self.assertEqual(current['Config']['Labels']['operator.label'],'retained')
            docker('exec',token,'python','-c',
                   'import os, ssl; assert os.environ["INHERITED"] == "after" and os.environ["OPERATOR"] == "retained"; '
                   'assert any(("commonName", "Disposable supervisor CA") in item '
                   'for cert in ssl.create_default_context().get_ca_certs() for item in cert["subject"])')
