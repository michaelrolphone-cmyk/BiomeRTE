"""Fresh, bounded sensor projections from the installed local vision socket."""
import hashlib
import json
import math
import time

def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def camera(sample, queried_at, received):
    frame = sample.get('frame') or {}
    packet = frame.get('sensor_packet') or {}
    bounds = frame.get('capture_host_monotonic_interval_s')
    if (not isinstance(bounds, (tuple,list)) or len(bounds)!=2 or not all(map(number,bounds))
            or not 0 <= bounds[0] <= bounds[1] <= received):
        return None
    source, boot = packet.get('receiver_id'), packet.get('boot_id')
    capture, frame_id = packet.get('capture_monotonic_us'), frame.get('frame_id')
    if not (isinstance(source,str) and source and isinstance(boot,str) and boot and type(capture) is int
            and capture > 0 and isinstance(frame_id,str) and frame_id):
        return None
    projection = {k:frame[k] for k in ('frame_id','source_id','width','height','sequence') if k in frame}
    projection.update(receiver_id=source,boot_id=boot,capture_monotonic_us=capture)
    return bounds[0], f'{source}:{boot}:{capture}', {'kind':'camera_capture','camera':projection}


def attitude(sample, queried_at, received):
    report = (sample.get('sensors') or {}).get('attitude') or {}
    data = report.get('data') or {}
    age = report.get('effective_age_ms')
    receiver, boot = data.get('receiver_id'), data.get('boot_id')
    tick, quaternion = data.get('observed_monotonic_us'), data.get('quaternion_wxyz')
    if (sample.get('fresh') is not True or report.get('valid') is not True or not number(age) or age < 0
            or not isinstance(receiver,str) or not receiver or not isinstance(boot,str) or not boot
            or type(tick) is not int or tick <= 0 or not isinstance(quaternion,list) or len(quaternion)!=4
            or not all(map(number,quaternion)) or abs(sum(x*x for x in quaternion)-1) > .02):
        return None
    # The service computed its conservative device-report age during this
    # local query. Subtracting it from query start yields a capture lower bound.
    projection = {k:data[k] for k in ('receiver_id','boot_id','observed_monotonic_us','report_sequence',
                  'quaternion_wxyz','product_part_number','accuracy','accuracy_rad','coordinate_frame','report') if k in data}
    return queried_at-age/1000, f'{receiver}:{boot}:{tick}', {'kind':'attitude_report','attitude':projection}


def lidar(sample, requested_at, received):
    heads = []
    identities = []
    for head in sample.get('sensors', []):
        lower = head.get('observed_monotonic_lower_s')
        raw = head.get('raw') or {}
        tick = raw.get('observed_monotonic_us')
        source = (head.get('sensor_id'), head.get('receiver_id'), head.get('boot_id'))
        if (head.get('ready') is not True or not number(lower) or not requested_at <= lower <= received
                or type(tick) is not int or tick <= 0 or not all(isinstance(s, str) and s for s in source)):
            continue
        heads.append(head)
        identities.append((*source, tick))
    if heads:
        # A signed multi-head sample is only as fresh as its oldest included grid.
        identity = hashlib.sha256(json.dumps(sorted(identities)).encode()).hexdigest()
        return min(head['observed_monotonic_lower_s'] for head in heads), 'lidar:' + identity, {
            'kind': 'lidar_ranges', 'robot_id': sample['robot_id'], 'units': 'mm', 'sensors': heads}


SOURCES = {
    'robot.vision.status:1': ('robot.vision.snapshot', camera),
    'robot.ahrs.status:1': ('robot.ahrs.snapshot', attitude),
    'robot.lidar.snapshot:1': ('robot.lidar.snapshot', lidar),
}
CONTRACTS = frozenset(SOURCES)


def capture(client, contract):
    if contract not in CONTRACTS:
        raise ValueError('Contract has no local fresh-sensor implementation')
    wall_start = time.time()
    start = time.monotonic()
    operation, extract = SOURCES[contract]
    until = start + 2
    while (query_started := time.monotonic()) < until:
        response = client.query(operation,{})
        received = time.monotonic()
        observation = (extract(response, start, received) if extract is lidar else
                       extract(response.get('snapshot') or {}, query_started, received))
        if observation:
            lower_bound, source_id, result = observation
            if start <= lower_bound <= received <= until:
                return dict(observed_at_ms=math.floor((wall_start + lower_bound-start)*1000),
                            source_id=source_id, result={'result':result})
        # Only active demand polls this owner-only local socket. Never refresh
        # the timestamp of an old frame when polling its current projection.
        time.sleep(min(.02,max(0,until-received)))
    raise ValueError('No timestamp-qualified new sensor observation')
