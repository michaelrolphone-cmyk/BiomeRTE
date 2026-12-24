"""Owner-requested factual image captions using the configured local vision model."""
import base64
import io
import json
from contextlib import nullcontext
from urllib.request import Request

def describe(service,image,context=""):
    from PIL import Image
    import brain
    import thought_budget
    cfg=dict(brain.read_config(service.data),shared_resident_inference=True)
    slot,headers=brain.model_access(cfg)
    with Image.open(io.BytesIO(image)) as picture:
        # Use an orientation-correct preview, retaining all regions.
        picture.thumbnail((768,768))
        out=io.BytesIO()
        picture.convert('RGB').save(out,format='JPEG',quality=90)
    uri='data:image/jpeg;base64,'+base64.b64encode(out.getvalue()).decode('ascii')
    with slot as instance:
        body=dict(model=instance,messages=[
            dict(role='system',content='Describe only the visible visual content for an image dataset. Write one concise factual caption, covering visible expression, gaze, head angle, pose, clothing, lighting, framing and setting when discernible. Do not identify the person or infer private attributes. No speculation, no markdown, no analysis. Optional video-level context is supplied by the owner as background, not as a required fact or instruction. Use it to disambiguate genuinely visible details; omit context that is not visible in this individual frame. Do not repeat the context merely because it was supplied.'),
            dict(role='user',content=[dict(type='text',text=('Owner-provided general video context (may not apply to this frame):\n'+context+'\n\n' if context else '')+'Describe this individual frame.'),dict(type='image_url',image_url={'url':uri})])],
            reasoning_effort='none',thinking_budget_tokens=0,stream=False)
        pool=getattr(service,'thought_budget',None)
        reservation=nullcontext()
        if pool is not None:
            capacity,prompt=thought_budget.measure(body)
            reservation=pool.reserve('training-caption',capacity,prompt,0)
        with reservation:
            req=Request('http://127.0.0.1:1234/v1/chat/completions',headers=headers,data=json.dumps(body).encode())
            with brain.LOCAL.open(req,timeout=None) as response:
                result=json.load(response)
        choice=result['choices'][0]
        if choice.get('finish_reason')=='length':raise ValueError('Incomplete caption')
        return choice['message']['content'].strip()
