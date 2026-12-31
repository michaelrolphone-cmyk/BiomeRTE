"""Registered, continuous SenseNova grounding of actual native planar placements.

The raster is derived from the current simulator geometry, not a synthesized
camera. The unchanged observed eye is included alongside it because the
upstream structured box contract accepts exactly one image reference.
Neither the renderer nor a model box is a physics authority: native grasp
validates the entire proposed destination.
"""
from dataclasses import dataclass,asdict
from io import BytesIO
import hashlib,math
from PIL import Image,ImageDraw,ImageFont
import grasp
from inference_observations import pixels


@dataclass(frozen=True)
class Plane:
    support: str
    x_min: float
    x_max: float
    z_min: float
    z_max: float
    height: float

    def valid_area(self):
        return self.x_min < self.x_max and self.z_min < self.z_max

@dataclass(frozen=True)
class Registration:
    plane: Plane
    width: int
    height: int
    plot: tuple

    def pixel(self,x,z):
        l,t,r,b=self.plot;p=self.plane
        return (l+(x-p.x_min)*(r-l)/(p.x_max-p.x_min),
                t+(z-p.z_min)*(b-t)/(p.z_max-p.z_min))

    def point(self,box):
        u,v=box_center(box)
        px,py=u*self.width,v*self.height
        l,t,r,b=self.plot;p=self.plane
        if not l<=px<=r or not t<=py<=b:
            raise ValueError("Grounded center lies outside the registered support plan")
        return (p.x_min+(px-l)*(p.x_max-p.x_min)/(r-l),
                p.z_min+(py-t)*(p.z_max-p.z_min)/(b-t))

    def metadata(self):
        return dict(plane=asdict(self.plane),imagePixels=[self.width,self.height],
                    plotPixels=list(self.plot),axes="Right = increasing room x; down = increasing room z; metres",
                    boxCenter="Continuous center of normalized image bounding box; no rounding or snapping")


def box_center(box):
    keys=("x1","y1","x2","y2")
    if not isinstance(box,dict) or set(box)!=set(keys):
        raise ValueError("A normalized box is required")
    a,b,c,d=(box[k] for k in keys)
    if any(type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<=1 for x in (a,b,c,d)) or a>c or b>d:
        raise ValueError("Invalid normalized grounding box")
    return (a+c)/2,(b+d)/2


def support_planes(state,target,names):
    """Discover available native support volumes, not automatic-placement sites.

    Native _fits uses a horizontally aligned footprint and its contact top.
    No sampled placement grid is used to admit a surface or choose a point.
    """
    p=grasp.pose(state,target);h=grasp.OBJECTS[target]["size"][1]
    exclude=set(grasp.supported(state,target))|{target}
    X,Z=grasp.ROOM_HALF_X,grasp.ROOM_HALF_Z
    def allowed(plane):
        return (plane.valid_area() and plane.height>=-.002
                and plane.height+h<=grasp.ROOM_TOP
                and (not grasp.heavy(target) or abs(plane.height+h/2-p[1])<=.01))
    floor=Plane("floor",-X,X,-Z,Z,0.)
    if allowed(floor):yield floor
    for key in names:
        if key in exclude or key not in grasp.OBJECTS:continue
        q=grasp.pose(state,key);w,_,d=grasp._size(key,q[3])
        plane=Plane(key,max(-X,q[0]-w/2),min(X,q[0]+w/2),
                    max(-Z,q[2]-d/2),min(Z,q[2]+d/2),grasp._top(key,q))
        if allowed(plane):yield plane


def position(state,target,registration,box,yaw):
    """Authoritative coordinate path; never choose a substitute on failure."""
    x,z=registration.point(box);h=grasp.OBJECTS[target]["size"][1]
    candidate=[x,registration.plane.height+h/2,z,yaw]
    return grasp.destination(state,target,candidate)


def _font(size):
    try:return ImageFont.truetype("DejaVuSans.ttf",size)
    except OSError:
        try:return ImageFont.load_default(size=size)
        except TypeError:return ImageFont.load_default()


def _picture(eye,title):
    # Raster size is a presentation detail, not a placement lattice.
    image=Image.new("RGB",(928,640),"#121820");draw=ImageDraw.Draw(image)
    draw.text((16,10),title,fill="white",font=_font(20))
    original=Image.open(BytesIO(pixels(eye)));original.load()
    original=original.convert("RGB");original.thumbnail((250,500),Image.Resampling.LANCZOS)
    image.paste(original,(654+(252-original.width)//2,64+(500-original.height)//2))
    draw.text((654,43),"Resident first-person eyes",fill="white",font=_font(15))
    return image,draw


def _encode(image):
    out=BytesIO();image.save(out,format="PNG");return out.getvalue()


def make_plan(state,target,plane,eye,yaw,names):
    eye=pixels(eye)
    image,draw=_picture(eye,"Metric room placement plan")
    # Preserve metric aspect ratio independently of selected support size.
    width,depth=plane.x_max-plane.x_min,plane.z_max-plane.z_min
    factor=min(570/width,480/depth);pw,pd=width*factor,depth*factor
    l=42+(570-pw)/2;t=80+(480-pd)/2;r,b=l+pw,t+pd
    reg=Registration(plane,*image.size,(l,t,r,b))
    draw.rectangle(reg.plot,fill="#d8e5e7",outline="#ffde78",width=3)
    draw.text((16,37),f"Support: {plane.support}  |  contact y={plane.height:.4f} m",fill="white",font=_font(17))
    draw.text((16,60),"Choose object CENTER in this registered rectangle.",fill="white",font=_font(14))
    draw.text((l,min(b+5,577)),f"X {plane.x_min:.3f} to {plane.x_max:.3f} m  →",fill="white",font=_font(14))
    draw.text((16,577),f"Z {plane.z_min:.3f} to {plane.z_max:.3f} m  ↓   requested yaw {yaw:.3f} rad",fill="white",font=_font(14))
    draw.text((16,600),"Red = object volume at this plane; green = moving object; gray = other height",fill="white",font=_font(12))
    own=set(grasp.supported(state,target))|{target}
    h=grasp.OBJECTS[target]["size"][1];bottom=plane.height
    rows=[]
    for key in names:
        if key==plane.support or key not in grasp.OBJECTS:continue
        p=grasp.pose(state,key);w,oh,d=grasp._size(key,p[3])
        lo,hi=max(p[0]-w/2,plane.x_min),min(p[0]+w/2,plane.x_max)
        zo,zi=max(p[2]-d/2,plane.z_min),min(p[2]+d/2,plane.z_max)
        if lo>hi or zo>zi:continue
        occupies=(key not in own and key!="rug" and target!="rug"
                  and bottom<grasp._top(key,p)-.005 and bottom+h>p[1]-oh/2+.005)
        rows.append((key,p,(lo,zo,hi,zi),occupies))
    # Underlying context first; highlighted obstructing and carried objects last.
    rows.sort(key=lambda q: (q[0] in own,q[3]))
    for key,p,(lo,zo,hi,zi),occupies in rows:
        a,c=reg.pixel(lo,zo),reg.pixel(hi,zi)
        color="#1f8b52" if key in own else "#b63f3f" if occupies else "#778c95"
        draw.rectangle((*a,*c),outline=color,width=2,fill="#f0b5b0" if occupies else None)
        if key in own or occupies:
            mx,mz=reg.pixel(max(lo,min(hi,p[0])),max(zo,min(zi,p[2])))
            draw.ellipse((mx-2,mz-2,mx+2,mz+2),fill=color)
            # Fit text in map area. A dense plot is supplemented by actual
            # object coordinates and support metadata in the request.
            draw.text((max(l,min(r-35,mx+4)),max(t,min(b-12,mz-8))),key,fill=color,font=_font(11))
    data=_encode(image)
    return data,reg,dict(reg.metadata(),sha256=hashlib.sha256(data).hexdigest(),
                         eyeSha256=hashlib.sha256(eye).hexdigest(),kind="native metric support-plane projection",
                         roomRevision=state.get("roomRevision"),target=target,yaw=yaw,
                         footprint=grasp._size(target,yaw))


def make_heading(state,target,eye):
    eye=pixels(eye)
    image,draw=_picture(eye,"Native object heading selection")
    cx,cy=314.,310.;radius=215.
    draw.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),fill="#dae4e7",outline="#ffde78",width=3)
    draw.line((cx-radius,cy,cx+radius,cy),fill="#445c67",width=2)
    draw.line((cx,cy-radius,cx,cy+radius),fill="#445c67",width=2)
    draw.text((cx-22,cy-radius-22),"-Z",fill="white",font=_font(16))
    draw.text((cx-22,cy+radius+5),"+Z",fill="white",font=_font(16))
    draw.text((cx+radius+7,cy-9),"+X",fill="white",font=_font(16))
    draw.text((cx-radius-29,cy-9),"-X",fill="white",font=_font(16))
    yaw=grasp.pose(state,target)[3];length=.8*radius
    draw.line((cx,cy,cx+math.sin(yaw)*length,cy+math.cos(yaw)*length),fill="#008449",width=5)
    draw.text((16,38),f"Target {target} | green = current yaw {yaw:.3f} rad",fill="white",font=_font(16))
    draw.text((16,595),"Ground a point in the desired facing direction from the dial's center.",fill="white",font=_font(14))
    data=_encode(image)
    return data,dict(kind="native yaw direction projection",imagePixels=list(image.size),centerPixels=[cx,cy],
                     dialRadiusPixels=radius,roomRevision=state.get("roomRevision"),target=target,
                     sha256=hashlib.sha256(data).hexdigest(),eyeSha256=hashlib.sha256(eye).hexdigest(),
                     axes="Right = +X, down = +Z; yaw zero = +Z")


def heading(metadata,box):
    u,v=box_center(box);w,h=metadata["imagePixels"];cx,cy=metadata["centerPixels"]
    dx,dz=u*w-cx,v*h-cy;dist=math.hypot(dx,dz)
    if not 0<dist<=metadata["dialRadiusPixels"]:
        raise ValueError("Heading ground point is not a direction on the registered dial")
    return math.atan2(dx,dz)
