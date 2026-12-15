"""Free-body quadruped. Only joint servos are driven. Travel comes from contact."""

import math
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from gaits import HZ, PLANT, STAND, targets
from clearance import CarpetContact, FootClearance, ground_height_mm


def vec(values):
    return " ".join(map(str, values))


def forward_objective(*, raw_score, speed, yaw, cross_ratio, foot_result,
                      failed, minimum_speed=8.0, max_yaw=15.0,
                      max_cross_ratio=0.35):
    """Keep mandatory locomotion ahead of optional efficiency in the search.

    Clearance alone can describe a slow, tidy shuffle. Conversely, body travel
    alone can come from dragging. Distinct score ranges prevent either from
    outranking a candidate that meets all declared walking requirements.
    """
    if min(minimum_speed, max_yaw, max_cross_ratio) <= 0:
        raise ValueError("Walking requirements must be positive")
    quality = float(np.clip(min(speed / minimum_speed,
                                max_yaw / max(max_yaw, abs(yaw)),
                                max_cross_ratio / max(max_cross_ratio, cross_ratio)), 0, 1))
    motion_pass = speed >= minimum_speed and abs(yaw) < max_yaw and cross_ratio < max_cross_ratio
    passed = bool(not failed and foot_result["passed"] and motion_pass)
    if failed:
        score = -500.0
    elif not foot_result["passed"]:
        score = -250 + 100 * foot_result["quality"] + float(np.clip(raw_score, -20, 20))
    elif not motion_pass:
        score = -100 + 40 * quality + 10 * math.tanh(raw_score / 20)
    else:
        score = float(np.clip(raw_score, -40, 200))
    return dict(score=float(score), passed=passed, motion_quality=quality)


def build(robot, scene, substeps=10):
    root = ET.Element("mujoco")
    ET.SubElement(root, "compiler", angle="degree")
    ET.SubElement(
        root,
        "option",
        timestep=str(1 / (HZ * substeps)),
        integrator="implicitfast",
        cone="elliptic",
        iterations="30",
        gravity="0 0 -9.81",
    )
    default = ET.SubElement(root, "default")
    ET.SubElement(
        default,
        "geom",
        friction=f'{scene["friction"]} .003 .0001',
        solref=f'{scene["contact_ms"]/1000} 1',
        solimp=".72 .94 .004",
        contype="2",
        conaffinity="1",
    )
    world = ET.SubElement(root, "worldbody")
    ET.SubElement(
        world,
        "geom",
        name="floor",
        type="plane",
        size="0 0 0.05",
        contype="1",
        conaffinity="2",
    )
    # Optional transverse seams make foot clearance matter. Static geometry only.
    if scene.get("ridge_mm"):
        radius = scene["ridge_mm"] / 1000
        for i in range(1, 16):
            ET.SubElement(
                world,
                "geom",
                type="capsule",
                size=str(radius),
                fromto=vec([i * 0.095, -1, 0, i * 0.095, 1, 0]),
                contype="1",
                conaffinity="2",
            )
    scale = scene.get("link_scale", 1) / 1000
    upper = robot["hip_to_knee_mm"] * scale
    reach, drop = np.array(robot["knee_to_toe_mm"]) * scale
    radius = robot["toe_radius_mm"] / 1000
    trunk = ET.SubElement(
        world, "body", name="base", pos=vec([0, 0, drop + radius + 0.009])
    )
    ET.SubElement(trunk, "freejoint")
    mass = robot["body_kg"] + scene.get("payload_g", 0) / 1000
    ET.SubElement(
        trunk,
        "geom",
        name="shell",
        type="box",
        size=vec(np.array(robot["plate_mm"]) / 2000),
        mass=str(mass),
    )
    actuators = ET.SubElement(root, "actuator")
    motor = robot["actuators"]
    for leg in robot["legs"]:
        name = leg["id"]
        first = ET.SubElement(
            trunk,
            "body",
            name=name + "H",
            pos=vec(np.array(leg["pivot_mm"]) / 1000),
            euler=vec(
                [
                    0,
                    0,
                    leg["yaw"]
                    + math.copysign(
                        scene.get("splay_deg", 0),
                        leg["pivot_mm"][0] * leg["pivot_mm"][1],
                    ),
                ]
            ),
        )
        ET.SubElement(
            first,
            "geom",
            type="capsule",
            size=".006",
            fromto=vec([0, 0, 0, upper, 0, 0]),
            mass=str(robot["upper_kg"]),
        )
        second = ET.SubElement(first, "body", name=name + "K", pos=vec([upper, 0, 0]))
        end = [reach, 0, -drop]
        ET.SubElement(
            second,
            "geom",
            type="capsule",
            size=".003",
            fromto=vec([0, 0, 0] + end),
            mass=str(robot["lower_kg"]),
        )
        ET.SubElement(
            second,
            "geom",
            name=name + "T",
            type="sphere",
            pos=vec(end),
            size=str(radius),
            mass=".001",
        )
        for j, (body, axis) in enumerate(((first, "0 0 1"), (second, "0 -1 0"))):
            joint = name + str(j)
            ET.SubElement(
                body,
                "joint",
                name=joint,
                type="hinge",
                axis=axis,
                armature=".000025",
                damping=".002",
                range="-80 80" if not j else "-40 65",
            )
            limit = motor["torque_nm"][j] * scene.get("power", 1)
            ET.SubElement(
                actuators,
                "position",
                joint=joint,
                kp=str(motor["kp"][j]),
                kv=str(motor["kv"][j]),
                forcerange=vec([-limit, limit]),
            )
    return mj.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))


class Arena:
    def __init__(self, robot, scene, substeps=10):
        self.robot, self.scene, self.substeps = robot, scene, substeps
        self.model = m = build(robot, scene, substeps)
        self.channels = np.array([x for leg in robot["legs"] for x in leg["channels"]])
        self.sign = np.array(
            [x for leg in robot["legs"] for x in (1, leg["lift_sign"])]
        )
        self.bias = np.array(
            [a for leg in robot["legs"] for a in leg["bias_deg"]], float
        )
        self.bias[::2] += scene.get("bias_deg", 0) * np.array([1, -1, -1, 1])
        self.slew = np.deg2rad(
            np.tile(robot["actuators"]["slew_deg_s"], 4) * scene.get("power", 1) / HZ
        )
        self.toes = [m.geom(leg["id"] + "T").id for leg in robot["legs"]]
        self.shell = m.geom("shell").id

    def run(self, controller, seconds, trace=None):
        if isinstance(controller, dict):
            # Optimize the same integer/interpolated waveform the ESP8266 runs.
            # A fresh experiment is required after this source change.
            from playback import forward_program, sample_program
            program = forward_program(self.robot, controller)
            period = sum(row[8] for row in program["frames"][program["loop"]:]) / 1000
            cycles = max(3, math.ceil(max(0, seconds - .24) / period))
            sampled = sample_program(program, cycles=cycles, include_return=False, tick_ms=10)
            return self.run_commands(sampled["targets_deg"], sample_ms=10, trace=trace)
        commands = targets(self.robot, controller, round(HZ * seconds))
        return self.run_commands(np.vstack((STAND, commands)), sample_ms=20, trace=trace)

    def run_commands(self, commands, sample_ms=10, trace=None):
        """Execute GPIO targets sampled at runtime ticks; row zero is time zero.

        Each target is held until the following sample. No chassis trajectory is
        imposed. The physics integration step remains independent of servo ticks.
        """
        m = self.model
        d = mj.MjData(m)
        commands = np.asarray(commands, dtype=float)
        if not (
            commands.ndim == 2 and commands.shape[1] == 8 and len(commands) >= 2
            and sample_ms > 0
            and np.isfinite(commands).all()
            and commands.min() >= 1
            and commands.max() <= 180
        ):
            raise ValueError("Invalid command")
        dt = sample_ms / 1000
        steps = round(dt / m.opt.timestep)
        if steps < 1 or abs(steps * m.opt.timestep - dt) > 1e-9:
            raise ValueError("Servo sample time must be a multiple of the integration timestep")
        seconds = (len(commands) - 1) * dt
        # Every trial starts from the same gravity-settled stand.
        q0 = np.deg2rad((STAND - PLANT)[self.channels] * self.sign + self.bias)
        d.qpos[7:] = d.ctrl[:] = q0
        mj.mj_step(m, d, nstep=HZ * self.substeps // 2)
        mj.mj_forward(m, d)
        start = d.qpos[:2].copy()
        goals = np.deg2rad((commands - PLANT)[:, self.channels] * self.sign + self.bias)
        carpet = CarpetContact(self)
        feet = FootClearance([leg["id"] for leg in self.robot["legs"]], self.scene)
        work = peak = cross = 0.0
        failed = False
        path = []
        saturated = 0
        for i, goal in enumerate(goals[:-1]):
            slew = self.slew * HZ * dt
            d.ctrl[:] += np.clip(goal - d.ctrl, -slew, slew)
            if self.scene.get("pile_mm", 0):
                for _ in range(steps):
                    mj.mj_forward(m, d)
                    d.qfrc_applied[:] = 0
                    carpet.apply(m, d)
                    mj.mj_step(m, d)
            else:
                mj.mj_step(m, d, nstep=steps)
            # Position-dependent arrays otherwise lag the integrated state one step.
            mj.mj_forward(m, d)
            rot = d.xmat[1]
            tilt = math.degrees(math.acos(max(-1, min(1, rot[8]))))
            peak = max(tilt, peak)
            x, y = (d.qpos[:2] - start) * 1000
            cross = max(cross, abs(y))
            work += abs(d.actuator_force * d.qvel[6:]).sum() * dt
            saturated += np.count_nonzero(
                abs(d.actuator_force) >= 0.99 * m.actuator_forcerange[:, 1]
            )
            path.append(float(x))
            toe = d.geom_xpos[self.toes]
            gap = 1000 * (toe[:, 2] - m.geom_size[self.toes, 0])
            gap -= ground_height_mm(toe[:, :2], self.scene)
            q = (commands[i] - PLANT)[self.channels] * self.sign
            contact = [bool(np.any(d.contact.geom == geom)) for geom in self.toes]
            feet.observe(q[1::2], np.rad2deg(d.qpos[7:])[::2], gap, contact, dt,
                         hip_goal_deg=q[::2] + self.bias[::2])
            if trace is not None:
                mj.mj_forward(m, d)
                points = np.vstack((d.xpos[1:], d.geom_xpos[self.toes]))
                trace.append(
                    dict(
                        t=(i + 1) * dt,
                        mm=np.round(1000 * points, 2).tolist(),
                        targets=commands[i].tolist(),
                        joints=np.rad2deg(d.qpos[7:]).round(2).tolist(),
                        toe_clearance_mm=np.round(gap, 3).tolist(),
                        toe_contact=contact,
                    )
                )
            if tilt > 48 or d.qpos[2] < 0.021 or self.shell in d.contact.geom:
                failed = True
                break
        if any(w.number for w in d.warning) or not np.isfinite(d.qpos).all():
            raise ArithmeticError("solver warning or non-finite state")
        yaw = math.degrees(math.atan2(rot[3], rot[0]))
        # Penalize bursts, drift, large yaw and stalls. No reward for commanded steps.
        half = len(path) // 2
        tail = (x - path[half]) / (dt * max(1, len(path) - half - 1))
        speed = x / (dt * len(path))
        score = (
            min(speed, (speed + tail) / 2)
            - 0.8 * cross / seconds
            - abs(yaw) * 0.65
            - 0.32 * peak
        )
        foot_result = feet.result()
        foot_result["measurement_interval_ms"] = sample_ms
        requirements = dict(minimum_speed=self.scene.get("minimum_progress_mm_s", 8.0),
                            max_yaw=self.scene.get("maximum_yaw_deg", 15.0),
                            max_cross_ratio=self.scene.get("maximum_cross_ratio", 0.35))
        objective = forward_objective(raw_score=score, speed=speed, yaw=yaw,
                                      cross_ratio=cross / max(float(x), 1e-9),
                                      foot_result=foot_result, failed=failed, **requirements)
        return dict(
            case=self.scene["id"],
            mm=float(x),
            side_mm=float(y),
            cross_mm=float(cross),
            mm_s=float(speed),
            tail_mm_s=float(tail),
            yaw_deg=yaw,
            tilt_deg=peak,
            saturation=float(saturated / (8 * len(path))),
            abs_work_j=float(work),
            seconds=len(path) * dt,
            foot_clearance=foot_result,
            carpet_engagements=carpet.engagements,
            carpet_releases=carpet.releases,
            locomotion_pass=objective["passed"],
            motion_quality=objective["motion_quality"],
            motion_requirements=requirements,
            failed=failed,
            score=objective["score"],
        )
