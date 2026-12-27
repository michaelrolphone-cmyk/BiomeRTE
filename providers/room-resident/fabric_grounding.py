"""Register material and world-space targets for SenseNova's bbox protocol."""
from io import BytesIO
from PIL import ImageDraw
import room_fabric
import sensenova_spatial as sp
def select(snapshot,goal,action,ground,target=None,field=None,hand=None):
    s=snapshot['geometryState'];q=s.get('quiltSurface')
    origin=room_fabric.material_status(s)+' material' if q else 'authored starting pose (not yet measured)'
    # The material view remains invertible even if an edge is folded behind itself.
    def panel(title,labels,project,marks,material=None):
        im,draw=sp._picture(snapshot['eye'],title)
        l,t,r,b=(38,75,594,549)
        draw.rectangle((l,t,r,b),fill='#273136',outline='white',width=2)
        def px(a,bv):return l+a*(r-l),t+bv*(b-t)
        if material is not None:
            points=[px(*project(p)) for p in material['uv']]
            for face in material['faces']:
                draw.polygon([points[i] for i in face],fill='#256a6a')
        labelled=[]
        for uv,name in marks:
            a,bv=project(uv);x,y=px(a,bv)
            if l<=x<=r and t<=y<=b:
                draw.ellipse((x-3,y-3,x+3,y+3),fill='#ffce64')
                w=min(156,max(20,len(name)*6));rect=(x+4,y-4,x+4+w,y+9)
                if not any(a<rect[2] and rect[0]<c and b0<rect[3] and rect[1]<d for a,b0,c,d in labelled):
                    draw.text((x+5,y-4),name,fill='white');labelled.append(rect)
        draw.text((16,568),labels,fill='white',font=sp._font(14))
        image=sp._encode(im);meta=dict(kind=title,surfaceSource=origin,imagePixels=list(im.size),plotPixels=[l,t,r,b],axes=labels,roomRevision=s.get('roomRevision'))
        box=ground(goal+'; '+title+'. Choose a point inside the registered rectangle; the other image is the actual resident eye.',image,meta)
        u,v=sp.box_center(box);u=(u*im.width-l)/(r-l);v=(v*im.height-t)/(b-t)
        if not(0<=u<=1 and 0<=v<=1):raise ValueError('Point outside the registered diagram')
        return u,v
    uv=[[0,0],[1,0],[.5,.5],[0,1],[1,1]]
    names=['left/head edge','right/head edge','middle','left/foot fringe','right/foot fringe']
    if target:
        import textiles,math
        stock=s['textiles']
        origin='measured textile surface, step '+str(stock['seq'])
        if field=='point':
            m=textiles.lookup(stock['pieces'],target)
            marks=[(m['uv'][i],','.join(f'{x:.3f}' for x in p)) for i,p in enumerate(m['p'])]
            u,v=panel('Material coordinates of '+target,'XYZ marks measured vertices. Choose inside the teal fabric.',lambda a:(a[0]/m['width'],a[1]/m['length']),marks,m)
            return [u*m['width'],v*m['length']]
        if field=='pressure':
            return panel('Grip closure','Left = open, right = fully squeezed',lambda p:p,[])[0]
        if field=='yaw':
            u,v=panel('Tool direction from centre','Right = +X, down = +Z',lambda p:p,[((.5,.5),'pivot')])
            return math.atan2(.5-v,u-.5)
        if field=='destination':
            grips=[h for side,h in stock['holds'].items() if h['id']==target and (hand is None or side==hand)]
            if len(grips)!=1:raise ValueError('Choose the hand holding the material point')
            hold=grips[0]
            x,y,z=hold['at']
            marks=[(t['p'],t['id']) for t in stock['tools']]+[(p,m['id']) for m in stock['pieces'] for p in m['p']]
            u,v=panel('Hand movement in plan','Current grip at centre. +/- 0.5 m. Right +X, down +Z.',lambda a:(.5+a[0]-x,.5+a[2]-z),marks)
            _,h=panel('Hand elevation','Current grip at centre. +/- 0.5 m. Up +Y.',lambda a:(.5+a[0]-x,.5+y-a[1]),marks)
            return [x+u-.5,y+.5-h,z+v-.5]
    if action=='grasp_fabric':
        marks=[(p,n+': '+','.join(f'{v:.2f}' for v in room_fabric.surface_point(s,p))) for p,n in zip(uv,names)]
        current=room_fabric.observe(s).get('armGeometry') or {}
        if current.get('current'):
            for side,arm in current['arms'].items():
                for joint in ('Shoulder','Wrist'):
                    sample=arm.get('nearestMaterialTo'+joint)
                    if sample:marks.append((sample['uv'],side+' '+joint.lower()+': '+str(round(sample['distanceMm']))+'mm'))
        return list(panel('Choose material point to pinch','Right = u; down = v toward fringe. XYZ metres; nearest arm points are measured distances, not limits.',lambda p:p,marks))
    # Two continuous views rather than a fixed handful of destination slots.
    import grasp
    room=[((s['x'],0,s['z']),'resident')]
    # Use the current catalogue and saved poses, not a list of places allowed
    # as destinations. Furniture surfaces are labelled at their real top;
    # contents still appear as registered points when their names overlap.
    for k,obj in sorted(grasp.OBJECTS.items(),key=lambda item: -item[1]['size'][0]*item[1]['size'][2]):
        if k=='quilt' or s.get('phoneHeld') and k=='phone':continue
        p=grasp.pose(s,k)
        room.append(((p[0],grasp._top(k,p),p[2]),obj.get('name',k)))
    room.extend((room_fabric.surface_point(s,p),n) for p,n in zip(uv,names))
    # Room bounds include all native grabbable and movable geometry and the air
    # around it; these merely calibrate the drawing, not the typed action API.
    xs=[-3,3]+[v[0] for v,n in room];zs=[-2.5,2.5]+[v[2] for v,n in room]
    lo,hi=min(xs),max(xs);near,far=min(zs),max(zs)
    u,v=panel('Choose held patch destination in plan','Right = +X; down = +Z, metres',lambda p:((p[0]-lo)/(hi-lo),(p[2]-near)/(far-near)),room)
    x,z=lo+u*(hi-lo),near+v*(far-near)
    top=max([grasp.ROOM_TOP]+[p[1] for p,n in room]);_,h=panel('Choose hand height at selected location','Top = ceiling; bottom = floor',lambda p:((p[0]-lo)/(hi-lo),1-p[1]/top),room)
    return [x,(1-h)*top,z]
