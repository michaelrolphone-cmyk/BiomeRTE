"""Release identity reported by the processes which actually loaded the code."""
import os
import re

from .release import identity


def component(release=None):
    revision = (release or identity()).get('commit')
    digest = os.environ.get('BIOME_SERVICE_IMAGE_DIGEST', '')
    return {'commit': revision if isinstance(revision, str) and re.fullmatch(r'[0-9a-f]{40}', revision) else None,
            'image_digest': digest if re.fullmatch(r'sha256:[0-9a-f]{64}', digest) else None}


def runtime_components(info, checkpoint_helper=None):
    # The Application and authority daemon share a process in the managed image.
    # The helper runs independently and reports its own release during a phase read.
    return {'controller_app': component(info.get('release')), 'service_daemon': component(),
            'checkpoint_helper': checkpoint_helper or {'commit': None, 'image_digest': None}}
