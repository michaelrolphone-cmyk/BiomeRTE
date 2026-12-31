"""Small CPU radial basis networks. Each action label owns a policy.

The hidden layer encodes continuous phase and proprioception. Fit the output
layer by weighted ridge regression on the current attempt, regularizing
toward the last accepted weights. Only weights and metrics survive a run.
"""
import base64
import math
import struct
from functools import lru_cache

SENSORS = 8
BONES = 17
POSE = BONES*4+3
MAX_ROWS = 128


def features(p, sensors, width):
    # Local receptive fields plus feedback units shared over the whole move.
    x = min(1., max(0.,p))*(width-1)
    h = [math.exp(-.68*(x-j)**2) for j in range(width)]
    norm = sum(h)
    return [v/norm for v in h]+[.09*math.tanh(v) for v in sensors]


def encode(rows):
    flat = [v for row in rows for v in row]
    return base64.b64encode(struct.pack('<%df'%len(flat),*flat)).decode('ascii')


@lru_cache(maxsize=32)
def decode(blob, size):
    return list(struct.iter_unpack('<%df'%size,base64.b64decode(blob)))


def forward(weights, x):
    out = [0.]*len(weights[0])
    for row,val in zip(weights,x):
        if abs(val)>1e-8:
            for i,w in enumerate(row):
                out[i] += val*w
    return out


def predict(net,p,sensors):
    return forward(decode(net['weights'],net['size']),features(p,sensors,net['width']))


def train(rows, previous=None, *, width=None):
    """Solve positive definite normal equations by Cholesky, all outputs together."""
    size = len(rows[0][2])
    width = previous['width'] if previous else width or max(12,min(48,round(len(rows)*.78)))
    n = width+SENSORS
    prior = decode(previous['weights'],size) if previous else None
    a = [[0.]*n for _ in range(n)]
    b = [[0.]*size for _ in range(n)]
    for i in range(n):
        a[i][i] = (.16 if prior else .002) if i<width else .18
        if prior:
            b[i] = [a[i][i]*v for v in prior[i]]
    for p,sensors,target,quality in rows:
        x = features(p,sensors,width)
        for i,v in enumerate(x):
            if abs(v)<1e-9:
                continue
            for j in range(i+1):
                a[i][j] += v*quality*x[j]
            for k,value in enumerate(target):
                b[i][k] += v*quality*value
    for i in range(n):
        for j in range(i+1):
            v = a[i][j]-sum(a[i][k]*a[j][k] for k in range(j))
            a[i][j] = math.sqrt(v) if i==j else v/a[j][j]
        for k in range(size):
            b[i][k] = (b[i][k]-sum(a[i][j]*b[j][k] for j in range(i)))/a[i][i]
    for i in reversed(range(n)):
        for k in range(size):
            b[i][k] = (b[i][k]-sum(a[j][i]*b[j][k] for j in range(i+1,n)))/a[i][i]
    return dict(width=width,size=size,weights=encode(b))


def rotation_error(pred, target):
    worst = 0.
    for i in range(0,4*BONES,4):
        q = pred[i:i+4]
        norm = math.hypot(*q)
        if not .58<norm<1.45:
            return math.inf
        dot = abs(sum(a*b for a,b in zip(q,target[i:i+4])))/norm
        worst = max(worst,2*math.acos(min(1.,dot)))
    return worst


def fit(rows, old, dress):
    rows = sorted(rows,key=lambda r:r[0])
    if len(rows)<14 or rows[0][0]>.1 or rows[-1][0]<.9:
        return None
    if max(b[0]-a[0] for a,b in zip(rows,rows[1:]))>.15:
        return None
    if not dress:
        # q and -q represent the same rotation. Fit the continuous lift.
        for a,b in zip(rows,rows[1:]):
            for i in range(0,BONES*4,4):
                q = b[2][i:i+4]
                if sum(x*y for x,y in zip(a[2][i:i+4],q))<0:
                    b[2][i:i+4] = [-v for v in q]
    # Score interpolated poses on withheld observations before refitting.
    test = rows[2:-1:5]
    net = train([r for j,r in enumerate(rows) if j%5!=2 or j==len(rows)-1],old)
    errors = []
    for p,s,y,_ in test:
        out = predict(net,p,s)
        if dress:
            errors.append(max(math.dist(out[:3],y[:3]),math.dist(out[3:],y[3:])))
        else:
            errors.append(max(rotation_error(out,y),4*math.dist(out[-3:],y[-3:])))
    error = sum(errors)/len(errors)
    if error>(.105 if dress else 1.05) or max(errors)>(.26 if dress else 2.1):
        return None
    result = train(rows,old)
    result.update(validation=round(error,5),samples=len(rows))
    return result


def faithful(candidate, anchor, dress):
    """Prevent self-imitation from learning to stand still to minimize slip."""
    total = 0.
    for i in range(49):
        ref, out = [predict(net,i/48,[0.]*SENSORS) for net in (anchor,candidate)]
        if dress:
            d = max(math.dist(ref[:3],out[:3]),math.dist(ref[3:],out[3:]))
            if d>.065:
                return False
        else:
            for k in range(0,4*BONES,4):
                norm = math.hypot(*ref[k:k+4])
                if norm<.58:
                    return False
                ref[k:k+4] = [v/norm for v in ref[k:k+4]]
            d = rotation_error(out,ref)
            if d>.55 or math.dist(ref[-3:],out[-3:])>.095:
                return False
        total += d
    return total/49 < (.03 if dress else .24)
