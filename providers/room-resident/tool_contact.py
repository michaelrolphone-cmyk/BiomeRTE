"""Native physical tool/contact metadata and one model-selected surface stroke.

The planning input is an authenticated observation of actual solved surface
guides, expressed relative to the resident's room/body frame in metres.
It is not a task-specific scripted gesture or a declared visual success.
"""
import math
import grasp


DIRECTIONS=("along","reverse")


def observe_groom(action,observed):
    """Keep a renderer witness for the requested hand/lock and operation."""
    target=action.get('groom') or (action.get('target') if action.get('action')=='groom' else None)
    if not target or not isinstance(observed,dict) or observed.get('actionId')!=action.get('id'):return False
    if observed.get('handGroom')!=target:return False
    contacts=observed.get('contacts');travel=observed.get('travelMm')
    if type(contacts)!=int or contacts<0 or type(travel) not in (float,int) or not math.isfinite(travel) or travel<0:
        return False
    old=action.get('groomReceipt') or {}
    if contacts<old.get('contacts',0) or travel<old.get('travelMm',0.):return False
    action['groomReceipt']=dict(target=target,contacts=contacts,travelMm=travel,
                                observed=contacts>0 and (travel>0 or target.endswith('_release')))
    return True


def tools(state):
    return [key for key,row in grasp.OBJECTS.items() if isinstance(row.get("tool"),dict)]


def tool_surface(key):
    return grasp.OBJECTS[key]["tool"]["contact"]["surface"]


def validate_sites(rows):
    if not isinstance(rows,list):raise ValueError("Observed physical surfaces must be a list")
    result={}
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get("id"),str) or not row["id"] or row["id"] in result:
            raise ValueError("Invalid observed contact surface identity")
        if not isinstance(row.get("kind"),str) or not row["kind"]:raise ValueError("Invalid observed contact surface kind")
        points=row.get("points")
        if not isinstance(points,list) or len(points)<2:raise ValueError("A contact stroke needs a measured surface curve")
        parsed=[]
        for point in points:
            if not isinstance(point,list) or len(point)!=6 or any(type(v) not in (int,float) or not math.isfinite(v) for v in point):
                raise ValueError("Invalid surface guide position or normal")
            normal=math.hypot(*point[3:])
            if normal<=0:raise ValueError("A contact surface requires a normal")
            parsed.append([*point[:3],*(v/normal for v in point[3:])])
        result[row["id"]]={"id":row["id"],"kind":row["kind"],"points":parsed}
    return result


def eligible_sites(key,sites):
    kind=tool_surface(key)
    return [name for name,row in sites.items() if row["kind"]==kind]


def trajectory(s,key,surface,direction):
    """Aim the tool's contact volume, not its origin, at a measured guide.

    Output one contact path, with a clear approach and retreat, followed by
    ordinary native release back at the original support. The actual solver
    measures bristle/guide contact; these are only motor targets.
    """
    if direction not in DIRECTIONS:raise ValueError("Choose a direction along or against the observed guide")
    tool=grasp.OBJECTS[key]["tool"];patch=tool["contact"]
    if patch["surface"]!=surface["kind"]:raise ValueError("Tool does not have a contact surface of that kind")
    root=(s["x"],s["z"],s["yaw"]);floor=grasp.platform(s,root[0],root[1])
    points=surface["points"] if direction=="along" else list(reversed(surface["points"]))
    # Physical tool length provides approach clearance, not a snapped goal.
    clearance=max(patch["halfExtent"])+patch["halfExtent"][1]
    def pose(point,offset):
        x,y,z,nx,ny,nz=point
        out=grasp.rotate_local([nx,ny,nz],root[2],0.)
        inside=[-v for v in out]
        yaw=math.atan2(inside[0],inside[2]);pitch=math.acos(max(-1.,min(1.,inside[1])))
        center=grasp._local(root,x,y+floor,z)
        contact=grasp.rotate_local(patch["center"],yaw,pitch)
        return [*(center[i]+offset*out[i]-contact[i] for i in range(3)),yaw,pitch]
    return [pose(points[0],clearance),*[pose(row,0.) for row in points],pose(points[-1],clearance)]
