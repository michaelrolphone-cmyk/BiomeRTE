"""Exact checkpoint transfer. Each committed SQLite slot is self-contained.

Independent gzip members isolate large typed arrays from changing JSON offsets.
On the tunnel, copy unchanged members from the last fetched snapshot by byte
range. A skipped checkpoint or a missing base always permits a new full fetch.
"""
import gzip
import hashlib
import io
import re
import struct

MAGIC = b'RoomDelta1'
HEADER = struct.Struct('!32s32sI')
RANGE = struct.Struct('!II')
LITERAL = 0xffffffff
# Match only the serializer's contiguous base64 fields. Correctness is
# independent of split points. Small arrays share a compression dictionary.
ARRAY = re.compile(rb'"data":"([A-Za-z0-9+/=]{8192,})"')


def digest(data):
    return hashlib.sha256(data).digest()


def encode(parts, limit):
    buf = io.BytesIO()
    blocks = []
    total = 0
    def append(raw):
        if not raw:
            return
        compressed = gzip.compress(raw, compresslevel=1, mtime=0)
        blocks.append((digest(compressed),buf.tell(),len(compressed)))
        buf.write(compressed)
    for part in parts:
        total += len(part)
        if total > limit:
            raise ValueError('oversize checkpoint')
        cursor = 0
        for field in ARRAY.finditer(part):
            start,end = field.span(1)
            append(part[cursor:start])
            for offset in range(start,end,65536):
                append(part[offset:min(end,offset+65536)])
            cursor = end
        append(part[cursor:])
    blob = buf.getvalue()
    if len(blob)>limit:
        raise ValueError('oversize packed checkpoint')
    return blob, blocks


def transfer(current, previous, requested):
    """Return the packet and a bounded index, never a chain of old snapshots."""
    blob,blocks = current
    index = (digest(blob), {key:(offset,n) for key,offset,n in blocks})
    if not previous or not blocks or requested != previous[0].hex():
        return blob,index
    buf = io.BytesIO()
    buf.write(MAGIC)
    buf.write(HEADER.pack(previous[0],index[0],len(blob)))
    for key,offset,n in blocks:
        ref = previous[1].get(key)
        if ref and ref[1] == n:
            buf.write(RANGE.pack(*ref))
        else:
            buf.write(RANGE.pack(LITERAL,n))
            buf.write(memoryview(blob)[offset:offset+n])
    return (buf.getvalue() if buf.tell()<len(blob) else blob),index


def restore(packet, base, limit):
    if not packet.startswith(MAGIC):
        return packet
    cursor = len(MAGIC)
    if len(packet)<cursor+HEADER.size:
        raise ValueError('truncated delta')
    parent,expected,total = HEADER.unpack_from(packet,cursor)
    cursor += HEADER.size
    if not base or digest(base)!=parent or total>limit:
        raise ValueError('invalid delta parent or size')
    buf = io.BytesIO()
    while cursor<len(packet):
        if cursor+RANGE.size>len(packet):
            raise ValueError('truncated range')
        offset,n = RANGE.unpack_from(packet,cursor)
        cursor += RANGE.size
        if offset==LITERAL:
            data,offset = packet,cursor
            cursor += n
        else:
            data = base
        if not n or offset+n>len(data) or buf.tell()+n>total:
            raise ValueError('invalid delta range')
        buf.write(memoryview(data)[offset:offset+n])
    result = buf.getvalue()
    if len(result)!=total or digest(result)!=expected:
        raise ValueError('checkpoint readback mismatch')
    return result
