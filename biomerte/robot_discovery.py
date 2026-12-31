"""Rank robot descriptors using recent provider observations and controller-owned leases."""
import math
import time

from . import providers
from .store import Fault

DESCRIPTOR = 'robot.descriptor:1'
SESSION = 'robot.session.control:1'
# Providers republish their cached descriptor every 15 seconds.
MAX_DESCRIPTOR_AGE_S = 45
MAX_BATTERY_AGE_S = 5


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_selection(requirements, goal):
    if not isinstance(requirements, dict) or set(requirements) - {'sensors', 'locomotion', 'localized_in'}:
        raise Fault('Expected robot requirements with sensors, locomotion or localized_in')
    sensors = requirements.get('sensors', [])
    if (not isinstance(sensors, list) or len(sensors) > 64 or
            any(not isinstance(s, str) or not s or len(s) > 128 for s in sensors)):
        raise Fault('Expected sensor types or declared sensor IDs')
    for name in ('localized_in', 'locomotion'):
        if name in requirements and (not isinstance(requirements[name], str) or not requirements[name]):
            raise Fault('Expected a robot requirement name for ' + name)
    if goal is not None and (not isinstance(goal, dict) or set(goal) != {'world_id', 'x_m', 'y_m'} or
            not isinstance(goal['world_id'], str) or not goal['world_id'] or
            not all(finite(goal[k]) for k in ('x_m', 'y_m'))):
        raise Fault('Expected a goal with world_id, x_m and y_m')


def robot_rows(tx, ctx, requirements, goal):
    validate_selection(requirements, goal)
    offers = [providers.effective_offer(tx, ctx, row)
              for row in tx.matching('offers', 'contract', (DESCRIPTOR, SESSION))]
    sessions = {}
    for offer in offers:
        if offer['contract'] == SESSION and providers.admitted(tx, offer):
            sessions.setdefault(offer.get('configuration', {}).get('robot_id'), []).append(offer)
    leases = {row['resource']: row for row in tx.matching('leases', 'state', ('bound', 'fencing', 'held'))
              if row.get('resource') and row.get('contract') == SESSION}
    now = time.time()
    rows = []
    for offer in offers:
        if offer['contract'] != DESCRIPTOR:
            continue
        cfg = offer.get('configuration', {})
        robot = cfg.get('robot_id')
        if not isinstance(robot, str) or not robot:
            continue
        descriptor = cfg.get('robot_descriptor')
        descriptor = descriptor if isinstance(descriptor, dict) else {}
        observed = descriptor.get('observed_at')
        fresh = (descriptor.get('robot_id') == robot and providers.admitted(tx, offer) and
                 finite(observed) and 0 <= now - observed <= MAX_DESCRIPTOR_AGE_S)
        row = {k: descriptor.get(k) for k in ('class', 'locomotion', 'power', 'docked')}
        verification = descriptor.get('drivetrain_verification')
        if descriptor.get('robot_id') == robot and isinstance(verification, dict):
            row['drivetrain_verification'] = verification
        row.update(id=offer['id'], robot_id=robot, provider=offer['provider'], resource=offer['resource'],
                   observed_at=observed, fresh=fresh, offer_state=offer['state'])
        sensors = descriptor.get('sensors')
        row['sensors'] = [dict(s, ready=fresh and s.get('ready') is True)
                          for s in (sensors if isinstance(sensors, list) else []) if isinstance(s, dict)]
        supported = {s[k] for s in row['sensors'] if s['ready'] for k in ('type', 'id') if isinstance(s.get(k), str)}
        motion = descriptor.get('motion') or {}
        ready = fresh and isinstance(motion, dict) and motion.get('ready') is True
        reason = motion.get('reason') if isinstance(motion, dict) else None
        row['motion'] = {'ready': ready, 'reason': None if ready else (reason if fresh else 'descriptor_unavailable')}
        matches = sessions.get(robot, [])
        session_resource = matches[0]['resource'] if len(matches) == 1 and matches[0]['provider'] == offer['provider'] else None
        lease = leases.get(session_resource)
        row['session'] = {'state': 'unknown' if not session_resource else 'held' if lease else 'free',
                          'resource': session_resource}
        if lease:
            row['session']['held_by'] = lease.get('owner')
        pose = descriptor.get('pose')
        located = (fresh and isinstance(descriptor.get('localized_in'), str) and
                   isinstance(pose, list) and len(pose) == 4 and
                   all(isinstance(r, list) and len(r) == 4 and all(finite(v) for v in r) for r in pose))
        world = descriptor['localized_in'] if located else None
        battery = descriptor.get('battery')
        sampled = descriptor.get('battery_observed_at')
        if descriptor.get('robot_id') != robot or not finite(sampled) or not 0 < sampled <= now:
            sampled = None
        battery_fresh = fresh and sampled is not None and now - sampled < MAX_BATTERY_AGE_S
        row.update(localized_in=world, pose=pose if located else None,
                   covariance=descriptor.get('covariance') if located else None,
                   battery_observed_at=sampled,
                   battery=battery if battery_fresh and finite(battery) and 0 <= battery <= 100 else None)
        if not fresh:
            row.update(power='unknown', docked='unknown')
        row['distance_m'] = (math.hypot(goal['x_m'] - pose[0][3], goal['y_m'] - pose[1][3])
                             if goal and located and goal['world_id'] == world else None)
        row['eligible'] = ready and row['session']['state'] == 'free'
        locomotion, location = requirements.get('locomotion', 'any'), requirements.get('localized_in')
        meets = (row['eligible'] and set(requirements.get('sensors', [])) <= supported and
                 (locomotion == 'any' or locomotion == row['locomotion']) and (not location or location == world))
        if not requirements or meets:
            rows.append(row)
    def rank(robot):
        distance, battery = robot['distance_m'], robot['battery']
        return (not robot['eligible'], distance is None, distance or 0,
                battery is None, -(battery or 0), robot['robot_id'], robot['id'])
    return sorted(rows, key=rank)
