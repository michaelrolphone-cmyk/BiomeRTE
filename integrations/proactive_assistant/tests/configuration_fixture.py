"""Public config.get:1 provider for the worker's native BPMN execution tests."""

import json
from pathlib import Path

from biomerte.store import uid


class ConfigurationFixture:
    provider = 'config-fixture'

    def __init__(self, app):
        defaults = Path(__file__).resolve().parents[1] / 'configuration-defaults.json'
        self.records = {(record['namespace'], record['key']): record['value']
                        for record in json.loads(defaults.read_text())}
        app.call('cap.define', {'name': 'config.get', 'inputs': {'namespace': 'str', 'key': 'str'},
                                'outputs': {'result': 'obj'}}, uid())
        app.call('cap.offer', {'contract': 'config.get:1', 'provider': self.provider,
                               'resource': 'configuration.site', 'configuration': {'effect_class': 'read'}}, uid())

    def serve(self, app):
        inbox = app.call('provider.poll', {'provider': self.provider})
        for fence in inbox['fences']:
            app.call('cap.fenced', {'provider': self.provider, 'lease': fence['id'],
                                    'generation': fence['generation']}, uid())
        for action in inbox['actions']:
            namespace, key = (action['inputs'][name] for name in ('namespace', 'key'))
            record = {'namespace': namespace, 'key': key, 'visibility': 'public',
                      'value': self.records[namespace, key]}
            args = {'provider': self.provider, 'operation': action['id'], 'generation': action['generation']}
            app.call('provider.claim', args, uid())
            app.call('provider.result', dict(args, state='succeeded', result={'result': record}), uid())
