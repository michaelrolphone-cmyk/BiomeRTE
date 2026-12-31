import assert from 'node:assert/strict';

// Receipt comparisons keep every controller field; Worker durations are per request.
export function stableToolResult(result){
 const {_meta,...value}=result;
 const {'biomerte/worker-timing':timing,...metadata}=_meta;
 assert.ok(Number.isFinite(timing.auth_ms)&&timing.auth_ms>=0);
 assert.ok(Number.isFinite(timing.total_ms)&&timing.total_ms>=timing.auth_ms);
 return Object.keys(metadata).length?{...value,_meta:metadata}:value;
}
