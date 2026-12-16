"""Keep sensor transport responsive while SLAM owns the parent interpreter."""
import copy
import logging
import multiprocessing
import queue
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from sensor_delivery import RecentReadings, freshness_window


def offer_latest(mailbox, value):
    """Replace a waiting snapshot without making a device ACK wait for the parent."""
    try:
        mailbox.put_nowait(value)
        return
    except queue.Full:
        pass
    try:
        mailbox.get_nowait()
    except queue.Empty:
        # The consumer may just have taken it, or the feeder may still be
        # serializing it. Retry the write once in case the slot is available.
        pass
    try:
        mailbox.put_nowait(value)
    except queue.Full:
        pass


class _QueueSink:
    def __init__(self, state_dir, delivery, images, window, config, actuator=None):
        self.service=SimpleNamespace(state_dir=Path(state_dir), config=config)
        self.delivery=delivery
        self.actuator=actuator
        self.actuator_mailbox = queue.Queue(maxsize=1) if actuator is not None else None
        if self.actuator_mailbox is not None:
            threading.Thread(target=self._write_actuator, name="actuator-projection", daemon=True).start()
        self.readings=RecentReadings(window)
        self.writer=threading.Thread(target=self._write, name='sensor-ingress-mailbox', daemon=True)
        self.writer.start()
        self.images=images
        self.error=None
    def publish(self, *args, **kwargs):
        # Queue residence and instrument age are different clocks. Preserve the
        # original capture interval for consumers even on a delayed Wi-Fi link.
        self.readings.put(args[2], ('packet',args,kwargs))

    def _write(self):
        while True:
            reading=self.readings.get()
            if reading is None:
                return
            captured, message=reading
            while not self.readings.closed:
                remaining=captured+self.readings.window-time.monotonic()
                if remaining<=0:
                    break
                try:
                    self.delivery.put(message, timeout=min(.1, remaining))
                    break
                except queue.Full:
                    continue
    def push_jpeg(self,*args):
        offer_latest(self.images, args)

    def publish_actuator(self, packet, interval):
        # A local one-slot mailbox never reads a multiprocessing pipe on
        # the device loop, even when the SLAM process stops draining it.
        offer_latest(self.actuator_mailbox, (packet, interval))

    def _write_actuator(self):
        while True:
            value = self.actuator_mailbox.get()
            if value is None:
                return
            offer_latest(self.actuator, value)

    def ingress_metrics(self, metrics):
        self.readings.put(time.monotonic(), ('metrics',dict(metrics)))

def _receiver_process(state_dir, delivery, stop, images, window, config, motion_outbox=None, actuator=None, control_settings=None, camera_enabled=True):
    from sensor_push import SensorPushReceiver
    receiver=SensorPushReceiver(_QueueSink(state_dir,delivery,images,window,config,actuator), camera_enabled=camera_enabled)
    if control_settings is not None:
        from actuator_control import ActuatorControl
        receiver.control = ActuatorControl(receiver, *control_settings)
    if motion_outbox is not None and receiver.sessions is None:
        from robot_sessions import RobotSessions
        receiver.sessions = RobotSessions(state_dir)
    receiver.stop=stop
    receiver.motion_outbox = motion_outbox
    receiver.metrics.update(execution='independent_process',worker_pid=multiprocessing.current_process().pid)
    try:
        receiver._run()
    finally:
        if actuator is not None:
            offer_latest(receiver.stream.actuator_mailbox, None)
            actuator.cancel_join_thread()
        if images is not None:
            images.cancel_join_thread()
        receiver.stream.readings.close()
        receiver.stream.writer.join()
        delivery.put(('end',))
        delivery.close()
        delivery.join_thread()

def _deliver(receiver):
    delivery=receiver._delivery_queue
    while True:
        try:
            message=delivery.get(timeout=.1)
        except queue.Empty:
            if not receiver.process.is_alive():
                receiver.stream.error='sensor_push:ingress_process_exited'
                return
            continue
        if message[0]=='end':return
        if message[0]=='metrics':
            receiver.metrics.update(message[1])
            continue
        _,args,kwargs=message
        if time.monotonic()-args[2]>receiver.delivery_window:
            continue
        try:
            receiver.stream.publish(*args,**kwargs)
            receiver.metrics['delivery_lag_s']=max(0.,time.monotonic()-args[2])
        except Exception as exc:
            receiver.stream.error='sensor_push_delivery:'+type(exc).__name__+':'+str(exc)[:120]
            logging.getLogger(__name__).exception('Sensor delivery failed')

def _deliver_images(receiver):
    while not receiver.stop.is_set():
        try:
            image=receiver._images.get(timeout=.25)
        except queue.Empty:
            if not receiver.process.is_alive():return
            continue
        receiver.stream.service.camera.push_jpeg(*image)


def _deliver_actuator(receiver):
    from robot_motion import ACTUATOR_IDLE_S
    while not receiver.stop.is_set():
        try:
            packet, interval = receiver._actuator.get(timeout=.2)
        except queue.Empty:
            if not receiver.process.is_alive():
                return
            continue
        if 0 <= time.monotonic() - packet["host_received_monotonic_s"] <= ACTUATOR_IDLE_S:
            try:
                receiver.stream.publish_actuator(packet, interval)
            except Exception:
                logging.getLogger(__name__).exception("Spider motion publication failed")


def start_isolated_receiver(receiver):
    # Preserve ordered samples inside the consumer's configured usable window.
    context=multiprocessing.get_context('spawn')
    receiver.stop=context.Event()
    receiver.delivery_window=freshness_window(receiver.stream.service)
    receiver._delivery_queue=context.Queue(maxsize=1)
    receiver._images=context.Queue(maxsize=1) if receiver.camera_enabled else None
    from spider_actuator import configured
    receiver._actuator = context.Queue(maxsize=1) if configured(receiver.config) else None
    from robot_motion import COMMAND
    service = receiver.stream.service
    enabled = COMMAND in getattr(service, "capabilities", ())
    settings = ((service.robot_identity, service.robot_definition["control"], enabled)
                if receiver._actuator is not None else None)
    if enabled and settings is None:
        receiver.motion_outbox = context.Queue(maxsize=1)
    # The child serves the same camera contract, including optional radio fields.
    # Carry the effective service settings across spawn rather than rebuilding a
    # partial service object that loses camera validation configuration.
    service_config=copy.deepcopy(receiver.stream.service.config)
    receiver.process=context.Process(target=_receiver_process,
        args=(str(receiver.stream.service.state_dir),receiver._delivery_queue,receiver.stop,receiver._images,receiver.delivery_window,service_config,receiver.motion_outbox,receiver._actuator,settings,receiver.camera_enabled),
        name='sensor-websocket-ingress',daemon=True)
    receiver.process.start()
    if receiver._actuator is not None:
        receiver._actuator_thread = threading.Thread(target=_deliver_actuator, args=(receiver,), daemon=True)
        receiver._actuator_thread.start()
    if receiver._images is not None:
        receiver._image_thread=threading.Thread(target=_deliver_images,args=(receiver,),name='pushed-camera-delivery',daemon=True)
        receiver._image_thread.start()
    receiver.thread=threading.Thread(target=_deliver,args=(receiver,),
        name='sensor-websocket-delivery',daemon=True)
    receiver.thread.start()
