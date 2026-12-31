"""Detached, durable adapter custody. Python 3.4+, no network dependency."""
import fcntl
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time


def save(path, value):
    fd, temporary = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, 'w') as out:
            json.dump(value, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
        directory = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read(path):
    with open(path) as source:
        return json.load(source)


def location(root, operation):
    return os.path.join(root, hashlib.sha256(operation.encode()).hexdigest())


def locked(path):
    handle = open(path, 'a')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def inspect(directory):
    result_path = os.path.join(directory, 'completion.json')
    if os.path.exists(result_path):
        return read(result_path)
    marker = os.path.join(directory, 'state.json')
    if not os.path.exists(marker):
        return {'state': 'starting'}
    state = read(marker)
    handle = locked(os.path.join(directory, 'custody.lock'))
    if handle is None:
        return state
    with handle:
        # Completion may commit after the first read and before custody releases.
        # Recheck both records before making a claim about execution.
        if os.path.exists(result_path):
            return read(result_path)
        state = read(marker)
        if state['state'] == 'starting':
            return {'state': 'not_started', 'reason': 'Runner exited before starting the adapter'}
    # A released custody lock with no completion cannot prove the effect.
    return {'state': 'interrupted', 'reason': 'runner lost custody; effect requires reconciliation',
            'last_observation': state, 'replay_allowed': False}


def ensure(root, operation, signature, argv, request, timeout=None):
    directory = location(root, operation)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    # Persist delivery preferences outside the execution identity. Reattaching
    # after a worker upgrade or rollback keeps the original runner's choice.
    request = dict(request)
    deliver_retained_output = request.pop('deliver_retained_output', False)
    spec = dict(operation=operation, signature=signature, argv=argv, request=request,
                timeout=timeout, cwd=os.getcwd(), environment=dict(os.environ))
    if deliver_retained_output:
        spec['deliver_retained_output'] = True
    # A separate preparation lock does not interfere with the lifetime custody lock.
    with open(os.path.join(directory, 'prepare.lock'), 'a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        path = os.path.join(directory, 'request.json')
        if os.path.exists(path):
            prior = read(path)
            if any(prior[k] != spec[k] for k in ('operation', 'signature', 'argv', 'request')):
                raise ValueError('Runner operation identity conflict')
        else:
            save(path, spec)
        custody = locked(os.path.join(directory, 'custody.lock'))
        if custody is not None:
            with custody:
                marker = os.path.join(directory, 'state.json')
                completion = os.path.join(directory, 'completion.json')
                if not os.path.exists(marker) and not os.path.exists(completion):
                    save(marker, dict(state='starting', operation=operation, signature=signature,
                                      observed_at=time.time()))
                    fd = custody.fileno()
                    # The child inherits the already-held lock. There is no gap
                    # in which a live prelaunch child could be declared absent.
                    try:
                        with open(os.path.join(directory, 'runner.log'), 'ab') as log:
                            child = subprocess.Popen(
                                [sys.executable, '-S', os.path.abspath(__file__), directory, str(fd)],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                start_new_session=True, pass_fds=(fd,))
                    except OSError as exc:
                        save(completion, dict(state='not_started', reason=str(exc)))
                    else:
                        reaper = threading.Thread(target=child.wait)
                        reaper.daemon = True
                        reaper.start()
    return inspect(directory)


def rearm_pure_cpu(root, operation, signature, argv, request, timeout=None):
    """Rearm only an interrupted pure CPU runner after local custody is absent.

    The adapter's separate durable attempt receipt reconciles the exact remote
    cgroup before another placement. Native terminal/Docker effects never use
    this exception. Retain every interrupted launch marker for audit.
    """
    directory = location(root, operation)
    observation = inspect(directory)
    if observation.get('state') not in ('interrupted', 'uncertain'):
        return observation
    with open(os.path.join(directory, 'prepare.lock'), 'a') as preparation:
        fcntl.flock(preparation, fcntl.LOCK_EX)
        custody = locked(os.path.join(directory, 'custody.lock'))
        adapter = locked(os.path.join(directory, 'rental-cpu-custody.lock'))
        if custody is None or adapter is None:
            if custody: custody.close()
            if adapter: adapter.close()
            return observation
        with custody, adapter:
            spec = read(os.path.join(directory, 'request.json'))
            if any(spec[k] != v for k,v in (('operation',operation),('signature',signature),('argv',argv),('request',request))):
                raise ValueError('Pure CPU runner identity conflict')
            marker=os.path.join(directory,'state.json')
            completion=os.path.join(directory,'completion.json')
            state=read(marker) if os.path.exists(marker) else {}
            result=read(completion) if os.path.exists(completion) else {}
            if result.get('state') in ('finished','not_started'):return result
            for pid in (state.get('adapter_pid'),result.get('adapter_pid')):
                if pid:
                    try:os.kill(int(pid),0)
                    except ProcessLookupError:pass
                    except PermissionError:return observation
                    else:return observation
            suffix=str(time.time_ns())
            for path in (marker,completion):
                if os.path.exists(path):os.replace(path,path+'.interrupted-'+suffix)
    return ensure(root,operation,signature,argv,request,timeout)


def run(directory, custody_fd=None):
    handle = (locked(os.path.join(directory, 'custody.lock')) if custody_fd is None
              else os.fdopen(custody_fd, 'a'))
    if handle is None:
        return
    with handle:
        marker = os.path.join(directory, 'state.json')
        if custody_fd is None and os.path.exists(marker):
            return  # Never replay a launch, even if its previous runner died.
        spec = read(os.path.join(directory, 'request.json'))
        if custody_fd is not None:
            prepared = read(marker)
            if (prepared.get('state') != 'starting' or
                    any(prepared.get(key) != spec[key] for key in ('operation', 'signature'))):
                return
        state = dict(state='launching', operation=spec['operation'],
                     signature=spec['signature'], runner_pid=os.getpid(), observed_at=time.time())
        save(marker, state)  # Must be durable BEFORE the adapter can have effects.
        process = None
        started = time.monotonic()
        try:
            adapter_input = spec['request']
            if spec.get('deliver_retained_output'):
                adapter_input = dict(adapter_input, deliver_retained_output=True)
            with open(os.path.join(directory, 'input.json'), 'wb') as inp:
                inp.write(json.dumps(adapter_input).encode())
            with open(os.path.join(directory, 'input.json'), 'rb') as inp, \
                    open(os.path.join(directory, 'stdout'), 'wb') as out, \
                    open(os.path.join(directory, 'stderr'), 'wb') as err:
                process = subprocess.Popen(spec['argv'], stdin=inp, stdout=out, stderr=err,
                                           cwd=spec['cwd'], env=spec['environment'], close_fds=True)
                state.update(state='running', adapter_pid=process.pid)
                while process.poll() is None:
                    state['observed_at'] = time.time()
                    save(marker, state)
                    if spec['timeout'] is not None and time.monotonic() - started >= spec['timeout']:
                        process.kill()
                        process.wait()
                        save(os.path.join(directory, 'completion.json'),
                             dict(state='uncertain', reason='Adapter timeout; inspect effects',
                                  returncode=process.returncode))
                        return
                    time.sleep(.2)
                for stream in (out, err):
                    stream.flush()
                    os.fsync(stream.fileno())
            save(os.path.join(directory, 'completion.json'),
                 dict(state='finished', returncode=process.returncode, observed_at=time.time()))
        except BaseException as exc:
            # No claim of quiescence: adapter descendants may still own effects.
            save(os.path.join(directory, 'completion.json'),
                 dict(state='uncertain' if process else 'not_started', reason=str(exc),
                      adapter_pid=process.pid if process else None))


if __name__ == '__main__':
    os.umask(0o077)
    run(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else None)
