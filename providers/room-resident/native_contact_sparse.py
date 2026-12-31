"""Mac-owned persistent sparse numerical worker; no production data custody."""
from __future__ import annotations
import hashlib
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import threading
import tempfile
import time

SOURCE = Path(__file__).with_name("native_contact_sparse.cc")
REQUEST = struct.Struct("<II")
ENTRY = struct.Struct("<iid")
RESPONSE = struct.Struct("<IiII4d")


class SparseUnavailable(RuntimeError):
    pass


def packet_shape(packet):
    if len(packet) < REQUEST.size:
        raise ValueError("Incomplete sparse contact matrix")
    marker, nnz = REQUEST.unpack_from(packet)
    batch = bool(marker & 0x80000000)
    n = marker & 0x7fffffff
    header = REQUEST.size+(4 if batch else 0)
    if len(packet) < header:
        raise ValueError("Incomplete sparse contact batch")
    cols = struct.unpack_from("<I",packet,REQUEST.size)[0] if batch else 1
    if not n or not cols or nnz>n*(n+1)//2 or len(packet)!=header+nnz*ENTRY.size+n*cols*8:
        raise ValueError("Invalid sparse contact matrix dimensions")
    return n,nnz,cols,header,batch


def validate_packet(packet):
    """Validate the actual binary shape before starting or writing to a worker."""
    n,nnz,cols,header,batch=packet_shape(packet)
    previous=(-1,-1)
    view=memoryview(packet)
    for row,col,value in ENTRY.iter_unpack(view[header:header+nnz*ENTRY.size]):
        key=row,col
        if col<0 or row<col or row>=n or key<=previous or not math.isfinite(value):
            raise ValueError("Invalid sparse contact matrix entry")
        previous=key
    if any(not math.isfinite(x[0]) for x in struct.iter_unpack("<d",view[header+nnz*ENTRY.size:])):
        raise ValueError("Invalid sparse contact RHS")
    return n


def build_worker(cache):
    if platform.system() != "Darwin":
        raise SparseUnavailable("Native sparse contact requires Apple Accelerate")
    compiler = shutil.which("clang++")
    if not compiler:
        raise SparseUnavailable("Native compiler is unavailable")
    digest = hashlib.sha256(SOURCE.read_bytes()+subprocess.check_output([compiler,"--version"])).hexdigest()
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    binary = cache/("contact-sparse-"+digest)
    if not binary.is_file():
        fd, path = tempfile.mkstemp(prefix="contact-sparse-", dir=cache)
        os.close(fd)
        try:
            run = subprocess.run([compiler,"-O3","-std=c++17",str(SOURCE),"-framework","Accelerate","-o",path],capture_output=True,text=True)
            if run.returncode:
                raise SparseUnavailable("Native sparse contact build failed: "+run.stderr)
            os.chmod(path,0o755)
            os.replace(path,binary)
        finally:
            if os.path.exists(path):
                os.unlink(path)
    return binary


def read_packet(stream, content_length):
    if content_length<REQUEST.size:
        raise ValueError("Incomplete sparse contact packet")
    header=read_exact(stream,REQUEST.size)
    marker,nnz=REQUEST.unpack(header)
    n=marker&0x7fffffff;cols=1
    if marker&0x80000000:
        if content_length<REQUEST.size+4:raise ValueError("Incomplete sparse contact batch")
        tail=read_exact(stream,4);header+=tail;cols=struct.unpack("<I",tail)[0]
    if not n or not cols or nnz>n*(n+1)//2 or content_length!=len(header)+nnz*ENTRY.size+n*cols*8:
        raise ValueError("Invalid sparse contact packet size")
    return header+read_exact(stream,content_length-len(header))


def read_exact(stream, count):
    data = bytearray()
    while len(data)<count:
        chunk = stream.read(count-len(data))
        if not chunk:
            raise SparseUnavailable("Native sparse contact process ended")
        data.extend(chunk)
    return bytes(data)


class NativeSparse:
    def __init__(self, cache):
        self.cache=Path(cache)
        self.lock=threading.Lock()
        self.proc=None

    def _start(self):
        try:
            binary=build_worker(self.cache)
            self.proc=subprocess.Popen([str(binary)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
        except (OSError,subprocess.SubprocessError) as error:
            raise SparseUnavailable("Native sparse contact worker failed to start") from error

    def _close(self):
        proc=self.proc
        self.proc=None
        if proc is not None:
            # Close the read side before waiting as well. A failed or
            # interrupted receipt must not deadlock a child writing a
            # remaining response into a full pipe.
            if proc.stdin:proc.stdin.close()
            if proc.stdout:proc.stdout.close()
            proc.wait()

    def close(self):
        with self.lock:
            self._close()

    def solve(self, packet):
        n=validate_packet(packet)
        _,_,cols,_,batch=packet_shape(packet)
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._close()
                self._start()
            try:
                start=time.perf_counter()
                stream=self.proc.stdin
                data=memoryview(packet)
                while data:
                    count=stream.write(data)
                    if not count:
                        raise SparseUnavailable("Native sparse contact write failed")
                    data=data[count:]
                raw=read_exact(self.proc.stdout,RESPONSE.size)
                count,status,reused,reserved,setup,factor,solve,residual=RESPONSE.unpack(raw)
                if count!=n or reserved!=(cols if batch else 0) or status>0 or reused not in (0,1):
                    raise SparseUnavailable("Invalid native sparse contact receipt")
                solution=read_exact(self.proc.stdout,8*n*cols) if status==0 else b""
                if status==0 and (not math.isfinite(residual) or any(not math.isfinite(x[0]) for x in struct.iter_unpack("<d",solution))):
                    raise SparseUnavailable("Nonfinite native sparse contact result")
                return raw+solution,{"status":status,"reused":bool(reused),"setupMs":setup,"factorMs":factor,"solveMs":solve,"relativeResidual":residual,"rhsColumns":cols,"ipcMs":(time.perf_counter()-start)*1000}
            except SparseUnavailable:
                self._close()
                raise
            except OSError as error:
                self._close()
                raise SparseUnavailable("Native sparse contact transport failed") from error
