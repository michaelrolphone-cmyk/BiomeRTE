"""Put sacred-volume metadata in the manifest the Pi file provider publishes."""
import json
import os
import tempfile

from usage import file_usage


def classify(directory):
    manifest = os.path.join(directory, 'manifest.json')
    with open(manifest) as source:
        config = json.load(source)
    with open(os.path.join(directory, 'replica-target.json')) as source:
        replica = json.load(source)['resource']
    if not isinstance(replica, str) or not replica:
        raise ValueError('Missing replica resource')

    wanted = dict(tier='sacred_primary', reserved_bytes=2 * 1024 ** 3,
                  replica_resource=replica, replication='asynchronous_verified_snapshots',
                  replica_status_contract='storage.sacred.status:1')
    prefix = ('Sacred Pi primary (2 GiB). The Mac retains verified snapshots; '
              'check storage.sacred.status:1 for freshness. ')
    changed = 0
    for offer in config['offers']:
        if offer.get('service') != 'file-storage':
            continue
        contract = offer['contract']
        if not contract.startswith('storage.file.') or not contract.endswith(':1'):
            continue
        metadata = dict(offer.get('configuration', {}))
        metadata.update(wanted)
        guide = file_usage(contract[len('storage.file.'):-2])
        guide.update(offer.get('usage', {}))
        if not guide['before'].startswith(prefix):
            guide['before'] = prefix + guide['before']
        if (metadata, guide) != (offer.get('configuration'), offer.get('usage')):
            offer.update(configuration=metadata, usage=guide)
            changed += 1
    if changed:
        fd, temporary = tempfile.mkstemp(dir=directory)
        try:
            with os.fdopen(fd, 'w') as output:
                json.dump(config, output, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, manifest)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return changed


if __name__ == '__main__':
    print('Sacred file offers configured:', classify(os.path.dirname(os.path.abspath(__file__))))
