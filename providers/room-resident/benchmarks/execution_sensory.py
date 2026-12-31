"""One advisory visual inference during a disposable enrolled Mac simulation.

Run from providers/room-resident with python3 -m benchmarks.execution_sensory.
No rental lifecycle operations, model startup, action dispatch or media logs.
"""
import argparse
import json
from pathlib import Path
import tempfile
import time

from execution_authority import ExecutionAuthority
from execution_director import Director
from execution_host import elapsed_ms, unpack
from execution_sources import physical_seed, stage
from inference_observations import Binding
from resident_nova import ready_provider
from sensenova_provider import build_request, interpret_response
import server


def fresh_eye(channel, revision, timeout, report):
    binding = Binding(channel, max_age=5)
    started, demand = time.perf_counter(), time.time()
    while time.perf_counter()-started < timeout:
        if channel.done.is_set():
            raise channel.failure or RuntimeError('Simulation stopped')
        # One locked sample for eye, body and tactile identities. Calling
        # measurements also requests a capture at the next accepted boundary.
        reply = channel.call('measurements', timeout=3)
        if (reply['host'], reply['epoch']) != (channel.host_id, channel.epoch):
            raise RuntimeError('Retired producer')
        sensors = reply['sensors']
        binding.update(sensors)
        eye = binding.meta
        if eye and eye['capturedAt'] >= demand and not eye['pending']:
            report['fresh_eye_seen'] = True

            def matches(name):
                row = sensors.get(name) or {}
                return (row.get('pending') is False
                        and (row.get('actionId') or None) == (eye.get('actionId') or None)
                        and all(row.get(k) == eye[k] for k in ('sequence', 'revision', 'bodyClock')))

            # An action in a replay may advance the revision after demand.
            # The producer validates the exact revision again on pixel read.
            image = binding.capture(time.time(), eye['revision'] if revision is None else revision)
            if image and matches('body') and eye['material']['bodyClock'] == eye['bodyClock']:
                report.update(eye_wait_ms=elapsed_ms(started), body_aligned=True,
                              tactile_aligned=matches('tactile'))
                return image, started
        channel.done.wait(.1)
    raise TimeoutError('No fresh aligned frame')


def verify(data, channel, revision, timeout, report):
    """Validate one advisory response on the active channel, retaining only metrics."""
    report.update(stage='discovery', ok=False, validated_answers=0)
    provider = ready_provider(data)
    if provider is None:
        report.update(stage='no_ready_session')
        return
    report.update(stage='eye')
    image, demand = fresh_eye(channel, revision, timeout, report)
    # Resolve the pinned JPEG in the standard provider path. Do not
    # read the pixels twice or use a retained observer preview.
    payload, candidates = build_request({}, 'Is a bed visible in this room view?',
                                        'verify', images={'room': image})
    report.update(stage='session_recheck')
    if getattr(ready_provider(data), 'id', None) != provider.id:
        raise RuntimeError('Session changed')
    before = channel.call('status')['materialClock'].get('acceptedSteps')
    report.update(stage='inference', eye_age_ms=(time.time()-image.meta['capturedAt'])*1000)
    start = time.perf_counter()
    result = provider.predict(payload)
    interpret_response(result, 'verify', candidates)
    report.update(inference_ms=elapsed_ms(start), demand_to_answer_ms=elapsed_ms(demand),
                  validated_answers=1, stage='metrics')
    after = channel.call('status')['materialClock'].get('acceptedSteps')
    if type(before) is int and type(after) is int:
        report['accepted_steps_during_request'] = after-before
    for name in ('transportMetrics', 'providerMetrics'):
        seconds = (result.get(name) or {}).get('wallSeconds')
        if type(seconds) in (int, float) and 0 <= seconds < float('inf'):
            report[name.removesuffix('Metrics')+'_ms'] = seconds*1000
    observed = result['transportMetrics'].get('observations') or {}
    if observed.get('route') == 'local' and observed.get('count') == 1:
        report.update(colocated=True, local_image_bytes=int(observed['localImageBytes']),
                      external_image_bytes=int(observed['externalImageBytes']))
    # The provider records request shape without its text or pixels.
    rid = result['transportMetrics']['requestId']
    receipt = provider.path/'inference-receipts'/(rid+'.json')
    if receipt.is_file():
        row = json.loads(receipt.read_text())
        if row['status'] == 'complete' and row['decisionTraceId'] == provider.decision_trace_id:
            report['request_payload_bytes'] = int(row['shape']['serializedBytes'])
    report.update(stage='complete', ok=True)


def run(data, timeout, report):
    from benchmarks.execution_replay import enrolled
    if ready_provider(data) is None:
        report.update(stage='no_ready_session')
        return
    report.update(stage='enrollment')
    view, model = enrolled(data)
    report.update(stage='startup')
    start = time.perf_counter()
    with stage() as (root, files, source), tempfile.TemporaryDirectory() as tmp, \
            ExecutionAuthority(Path(tmp)/'control.db') as authority:
        origin = physical_seed(view, source, Path(tmp))
        authority.seed(origin, clock=unpack(origin)['state']['clock'])
        director = Director(authority, source, model=model, files=files, root=root)
        with director.run(timeout=timeout) as channel:
            report.update(stage='eye', startup_ms=elapsed_ms(start))
            verify(data, channel, view['roomRevision'], timeout, report)
            if not report['ok']:
                return
            report.update(stage='drain', ok=False)
    report.update(stage='complete', ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=server.DEFAULT)
    parser.add_argument('--timeout', type=int, default=180, help='Startup and eye wait limits in seconds each')
    opts = parser.parse_args()
    report = dict(stage='discovery', ok=False, validated_answers=0)
    try:
        run(opts.data, opts.timeout, report)
    except Exception as error:
        report['error'] = type(error).__name__
    print(json.dumps(report, allow_nan=False), flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
