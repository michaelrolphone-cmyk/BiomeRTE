"""Optional copy/literal transfer of exact v1 checkpoint blocks between helpers."""
import base64
import hashlib

from .checkpoint_chunks import BLOCK_BYTES, ChunkError, valid_digest, verified_shard

MAX_SHARD = 4 * 1024 * 1024
MAX_LITERAL = 16 * 1024


def common_edge(first, second, limit):
    """Compare in pages so Python needn't loop over every equal historical byte."""
    offset = 0
    while offset < limit:
        end = min(limit, offset + 8192)
        if first[offset:end] != second[offset:end]:
            while offset < end and first[offset] == second[offset]:
                offset += 1
            break
        offset = end
    return offset


def block_patches(previous, current, wanted, read):
    """Only offer a compact single-splice recipe; normal v1 delivery is the fallback."""
    patches = {}
    for prefix, shard in current.items():
        old = previous.get(prefix)
        if (not old or old["digest"] == shard["digest"] or
                max(old["bytes"], shard["bytes"]) > MAX_SHARD or
                not any(b["digest"] in wanted for b in shard["blocks"])):
            continue
        try:
            a = verified_shard(old, read)
            b = verified_shard(shard, read)
        except (ChunkError, OSError):
            # A previously staged predecessor may already have been collected.
            continue
        limit = min(len(a), len(b))
        left = common_edge(a, b, limit)
        right = common_edge(a[::-1], b[::-1], limit - left)
        tail = len(b) - right
        if tail - left > MAX_LITERAL:
            continue
        for index, block in enumerate(shard["blocks"]):
            if block["digest"] not in wanted or block["bytes"] < 1024:
                continue
            start = index * BLOCK_BYTES
            end = start + block["bytes"]
            parts = []

            def copy(first, last):
                while first < last:
                    slot, offset = divmod(first, BLOCK_BYTES)
                    size = min(last - first, BLOCK_BYTES - offset)
                    parts.append([old["blocks"][slot]["digest"], offset, size])
                    first += size

            copy(start, min(end, left))
            value = b[max(left, start):min(tail, end)]
            if value:
                parts.append(base64.b64encode(value).decode("ascii"))
            if end > tail:
                offset = len(a) - len(b)
                copy(max(start, tail) + offset, end + offset)
            if len(value) + 256 * len(parts) < block["bytes"]:
                patches[block["digest"]] = dict(digest=block["digest"], bytes=block["bytes"], copy_v1=parts)
    return patches


def expand(block, read):
    """Enforce size/bounds and verify the requested digest before any durable put."""
    parts, size = block["copy_v1"], block.get("bytes")
    if (not isinstance(parts, list) or not 1 <= len(parts) <= 64 or
            type(size) is not int or not 0 < size <= BLOCK_BYTES):
        raise ChunkError("Invalid checkpoint copy recipe")
    output = bytearray()
    for part in parts:
        if isinstance(part, str):
            if len(part) > ((MAX_LITERAL + 2) // 3) * 4:
                raise ChunkError("Oversized checkpoint literal")
            data = base64.b64decode(part, validate=True)
        elif (isinstance(part, list) and len(part) == 3 and
              type(part[1]) is int and type(part[2]) is int and
              0 <= part[1] < BLOCK_BYTES and 0 < part[2] <= size - len(output)):
            key, offset, length = part
            source = read(valid_digest(key))
            if offset + length > len(source):
                raise ChunkError("Invalid checkpoint copy bounds")
            data = source[offset:offset + length]
        else:
            raise ChunkError("Invalid checkpoint copy part")
        if not data or len(output) + len(data) > size:
            raise ChunkError("Invalid expanded checkpoint block size")
        output.extend(data)
    if len(output) != size or hashlib.sha256(output).hexdigest() != valid_digest(block["digest"]):
        raise ChunkError("Reconstructed checkpoint block differs from the requested digest")
    return bytes(output)


def spans(data):
    """Stable byte ranges between canonical _receipt rows, including their delimiters."""
    start = 0
    while start < len(data):
        end = data.find(b',["_receipt","', start + 1)
        if end < 0:
            end = len(data)
        yield start, end
        start = end


def summarize(shard, read):
    """Describe bytes held by this standby without sending historical receipt values."""
    if shard["bytes"] > MAX_SHARD:
        return None
    result = []
    for block in shard["blocks"]:
        raw = read(block["digest"])
        if len(raw) != block["bytes"] or hashlib.sha256(raw).hexdigest() != block["digest"]:
            raise ChunkError("Invalid retained receipt base")
        for start, end in spans(raw):
            if end - start >= 32:
                row = hashlib.sha256(raw[start:end]).hexdigest()[:32]
                result.append([row, block["digest"], start, end - start])
                if len(result) > 384:
                    return None
    return result


def matching_parts(raw, key, summary):
    by_hash = {entry[0]: entry[1:] for entry in summary}
    parts = []
    literal = bytearray()
    copied = 0
    for first, last in spans(raw):
        data = raw[first:last]
        span = by_hash.get(hashlib.sha256(data).hexdigest()[:32])
        if not span or span[2] != len(data):
            literal.extend(data)
            if len(literal) > MAX_LITERAL:
                return None
            continue
        if literal:
            parts.append(base64.b64encode(literal).decode("ascii"))
            literal.clear()
        source, offset, length = span
        if parts and isinstance(parts[-1], list) and parts[-1][0] == source and parts[-1][1] + parts[-1][2] == offset:
            parts[-1][2] += length
        else:
            parts.append([source, offset, length])
        copied += length
        if len(parts) > 63:
            return None
    if literal:
        parts.append(base64.b64encode(literal).decode("ascii"))
    if copied < max(1024, len(raw) // 4, 256 * len(parts)) or len(parts) > 64:
        return None
    return dict(digest=key, bytes=len(raw), copy_v1=parts)


def proof(store, binding, target_ref, keys, summary):
    """Domain-separated attestation by the standby that verified its retained v1 base."""
    import hmac
    from .checkpoint_chunks import canonical
    return hmac.digest(store.key, canonical(["receipt-copy-base/1", store.scope_digest,
                        binding, target_ref, sorted(keys), summary]), "sha256").hex()


def pull_basis(store, binding, base_ref, target_ref, target_buckets, keys, summarized):
    """Build bounded hints only from exact signed state still retained on the standby."""
    from .checkpoint_chunks import canonical
    prior = store.receipt_buckets(base_ref, binding)
    if not prior or base_ref["sequence"] >= target_ref["sequence"]:
        return None
    buckets = {}
    used = 0
    for prefix in sorted({target_buckets[k] for k in keys if k in target_buckets}):
        shard = prior.get(prefix)
        if not shard:
            continue
        digest = shard["digest"]
        try:
            if digest not in summarized:
                if len(summarized) >= 256:
                    summarized.clear()
                summarized[digest] = summarize(shard, store.chunks.get)
        except (OSError, ChunkError):
            continue
        rows = summarized[digest]
        if not rows:
            continue
        size = len(canonical(rows))
        if used + size > 128 * 1024 or len(buckets) >= 8:
            break
        used += size
        buckets[prefix] = rows
    if not buckets:
        return None
    summary = {"base": base_ref, "buckets": buckets}
    return {"summary": summary, "proof": proof(store, binding, target_ref, keys, summary)}


def offered_bases(store, binding, reference, keys, attestation):
    """Only offer deltas for targets in a live, grant-bound, already requested offer pin."""
    import hmac
    from .checkpoint_chunks import canonical
    if not isinstance(attestation, dict) or not isinstance(attestation.get("proof"), str):
        return {}
    summary = attestation.get("summary")
    if not isinstance(summary, dict) or len(canonical(summary)) > 129 * 1024:
        return {}
    base = summary.get("base")
    if (not isinstance(base, dict) or base.get("service_id") != store.service_id or
            type(base.get("sequence")) is not int or not isinstance(reference, dict) or
            type(reference.get("sequence")) is not int or not 0 <= base["sequence"] < reference["sequence"] or
            not hmac.compare_digest(attestation["proof"], proof(store, binding, reference, keys, summary))):
        return {}
    prior = summary.get("buckets")
    if not isinstance(prior, dict) or len(prior) > 8:
        return {}
    selected = {}
    target = store.receipt_buckets(reference, binding, offered=True)
    for prefix, rows in prior.items():
        shard = target.get(prefix)
        if not shard or not isinstance(rows, list) or len(rows) > 384:
            continue
        for block in shard["blocks"]:
            if keys.get(block["digest"]) == block["bytes"]:
                selected[block["digest"]] = (base, prefix, rows)
    return selected
