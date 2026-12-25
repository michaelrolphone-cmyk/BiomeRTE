"""Private, resumable owner uploads and local MFLUX dataset preparation."""
import base64
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import uuid
from fractions import Fraction
from training_caption import DEFAULT_CAPTION_PROMPT

CHUNK=32768
ID=re.compile(r'[a-f0-9]{32}')
FORMATS='mov,matroska,webm,avi,mpeg,mpegts,flv,ogg,mxf,asf'

def binary(name):
    path=shutil.which(name) or '/opt/homebrew/bin/'+name
    if not Path(path).is_file():
        raise ValueError(name+' is not installed on this Mac')
    return path

def write_json(path,data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,ensure_ascii=False))
    os.replace(tmp,path)

class TrainingLibrary:
    def __init__(self,data,captioner=None):
        self.root=data/'mflux-training'
        self.root.mkdir(mode=0o700,exist_ok=True)
        self.sources=self.root/'sources'
        self.sources.mkdir(mode=0o700,exist_ok=True)
        self.datasets=self.root/'datasets'
        self.datasets.mkdir(mode=0o700,exist_ok=True)
        self.groups_path=self.root/'groups.json'
        self.caption_settings_path=self.root/'caption-settings.json'
        self.recaption_receipts=self.root/'recaption-receipts'
        self.recaption_receipts.mkdir(mode=0o700,exist_ok=True)
        self.lock=threading.RLock()
        self.worker=None
        self.captioner=captioner
        self.caption_worker=None
        self.caption_stop=threading.Event()
        self.priority=threading.Event()
        self._priority_sources=set();self._caption_sources=set()
        self._priority_jobs={};self._active_caption=None;self._caption_claims={};self.owner_caption_priority=lambda:False
        for path,record in self._records():self._update_priority(path,record)
        self._recover_caption_jobs()
        self._recover_group_uploads()
        self._start_worker()
        self._start_caption_worker()

    def _folder(self,key):
        if not isinstance(key,str) or not ID.fullmatch(key): raise ValueError('Invalid source')
        path=self.sources/key
        if not path.is_dir() or path.is_symlink(): raise ValueError('Source not found')
        return path

    def _read(self,path):
        return json.loads((path/'manifest.json').read_text())

    def _update_priority(self,path,record):
        job=record.get('captionJob') or {}
        pending=job.get('status') in ('queued','running') or job.get('current') is not None or job.get('remoteCurrent') is not None
        if pending:self._caption_sources.add(path.name)
        else:self._caption_sources.discard(path.name)
        active=job.get('priority',False) and pending
        if active:
            self._priority_sources.add(path.name);self._priority_jobs[path.name]=job.get('id')
        else:
            self._priority_sources.discard(path.name);self._priority_jobs.pop(path.name,None)
        if self._priority_sources:self.priority.set()
        else:self.priority.clear()

    def active_caption_priority(self):
        # The callback is sampled by the runtime while this exact caption
        # waits for admission. A different source's priority cannot promote it.
        with self.lock:
            active=self._active_caption
            if active is None:return False
            source,job_id=active
            source_priority=self._priority_jobs.get(source)==job_id
        return source_priority or bool(self.owner_caption_priority())

    def _write(self,path,record):
        write_json(path/'manifest.json',record)
        self._update_priority(path,record)

    def _records(self):
        return [(p,self._read(p)) for p in sorted(self.sources.iterdir())
                if ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink() and (p/'manifest.json').is_file()]

    def caption_pending(self):
        with self.lock:return bool(self._caption_sources)

    @staticmethod
    def _member(source,frame):
        # The sampled timestamp distinguishes a new sample reusing an index.
        return dict(source=source,index=frame['index'],seconds=frame['seconds'])

    @staticmethod
    def _member_key(member):
        return (member['source'],member['index'],member['seconds'])

    def _groups(self):
        return json.loads(self.groups_path.read_text()) if self.groups_path.is_file() else []

    def _group(self,groups,key):
        group=next((g for g in groups if g['id']==key),None)
        if group is None:raise ValueError('Training group not found')
        return group

    def _dataset(self,key):
        if not isinstance(key,str) or not ID.fullmatch(key):raise ValueError('Invalid prepared dataset')
        path=self.datasets/key
        if path.is_symlink() or not (path/'manifest.json').is_file():raise ValueError('Prepared dataset not found')
        record=json.loads((path/'manifest.json').read_text())
        if record.get('id')!=key or record.get('count')!=len(record.get('frames',[])):raise ValueError('Invalid prepared dataset manifest')
        return record

    def _available(self,records=None):
        return {self._member_key(self._member(r['id'],f)):(p,r,f)
                for p,r in (self._records() if records is None else records) if r['status']=='ready' for f in r['frames']}

    @staticmethod
    def _group_sources(group):
        # Older groups derive source association from their existing exact
        # selected members. New associations persist independently.
        return list(dict.fromkeys([*group.get('sources',[]),*(m['source'] for m in group['members'])]))

    def _group_view(self,group,available=None):
        if available is None:available=self._available()
        count=sum(self._member_key(m) in available for m in group['members'])
        return dict(group,sources=self._group_sources(group),availableCount=count,missingCount=len(group['members'])-count)

    def _admit_group_upload(self,group_id,record):
        # Store the chosen group in the group catalog itself, not an
        # upload request or worker's stale copy of a source manifest.
        groups=self._groups();group=self._group(groups,group_id);source=record['id']
        if source in group.get('uploadReceipts',[]):return
        group['sources']=list(dict.fromkeys([*self._group_sources(group),source]))
        group['pendingUploads']=list(dict.fromkeys([*group.get('pendingUploads',[]),source]))
        write_json(self.groups_path,groups)
        if record['status']=='ready':self._recover_group_uploads([(None,record)])

    def _recover_group_uploads(self,records=None):
        # One atomic catalog write includes the selection and its receipt.
        # A retry after the owner deselects a frame cannot silently re-add it.
        with self.lock:
            groups=self._groups()
            pending={source for g in groups for source in g.get('pendingUploads',[])}
            if not pending:return
            ready={r['id']:r for _,r in (self._records() if records is None else records)
                   if r['status']=='ready' and r['id'] in pending}
            if not ready:return
            changed=False
            for group in groups:
                done=[source for source in group.get('pendingUploads',[]) if source in ready]
                if not done:continue
                members={self._member_key(m):m for m in group['members']}
                receipts=set(group.get('uploadReceipts',[]))
                for source in done:
                    if source not in receipts:
                        for frame in ready[source]['frames']:
                            if frame['selected']:
                                m=self._member(source,frame);members[self._member_key(m)]=m
                        receipts.add(source)
                    changed=True
                group['members']=list(members.values())
                group['uploadReceipts']=sorted(receipts)
                group['pendingUploads']=[source for source in group['pendingUploads'] if source not in done]
            if changed:write_json(self.groups_path,groups)

    def create_group(self,spec):
        name=spec.get('name');key=spec.get('requestId') or uuid.uuid4().hex
        if not isinstance(name,str) or not name.strip():raise ValueError('Enter a training group name')
        if not isinstance(key,str) or not ID.fullmatch(key):raise ValueError('Invalid group identity')
        dataset=spec.get('dataset')
        with self.lock:
            groups=self._groups()
            old=next((g for g in groups if g['id']==key),None)
            if old:
                if old.get('seedDataset')!=dataset:raise ValueError('Group creation receipt conflict')
                return self._group_view(old)
            members=[];linked=[]
            if dataset:
                record=self._dataset(dataset)
                # Import the exact immutable training manifest, not the
                # currently selected source frames. Keep unresolved members.
                members=[self._member(f['source'],f) for f in record['frames']]
                linked=[dataset]
            group=dict(id=key,name=name.strip(),members=members,sources=list(dict.fromkeys(m['source'] for m in members)),datasets=linked,seedDataset=dataset)
            groups.append(group);write_json(self.groups_path,groups)
            return self._group_view(group)

    def rename_group(self,key,spec):
        name=spec.get('name')
        if not isinstance(name,str) or not name.strip():raise ValueError('Enter a training group name')
        with self.lock:
            groups=self._groups();group=self._group(groups,key);group['name']=name.strip()
            write_json(self.groups_path,groups)
            return self._group_view(group)

    def edit_group(self,key,spec):
        with self.lock:
            groups=self._groups();group=self._group(groups,key)
            available=self._available()
            members={self._member_key(m):m for m in group['members']}
            associated=self._group_sources(group)
            if 'associate' in spec:
                add=spec['associate'];sources=spec.get('sources',[spec.get('source')])
                if type(add)!=bool or not isinstance(sources,list) or not sources:raise ValueError('Choose sources and source association')
                for source in sources:self._folder(source)
                if add:associated=list(dict.fromkeys([*associated,*sources]))
                else:
                    removed=set(sources);associated=[source for source in associated if source not in removed]
                    members={k:m for k,m in members.items() if k[0] not in removed}
                    group['pendingUploads']=[source for source in group.get('pendingUploads',[]) if source not in removed]
                group['sources']=associated;group['members']=list(members.values());write_json(self.groups_path,groups)
                return self._group_view(group,available)
            if spec.get('removeUnavailable') is True:
                members={k:m for k,m in members.items() if k in available}
            else:
                source=spec.get('source');path=self._folder(source);record=self._read(path)
                if record['status']!='ready':raise ValueError('Sampling not complete')
                if 'index' in spec:
                    index=spec['index'];included=spec.get('included')
                    if type(index)!=int or type(included)!=bool:raise ValueError('Choose an exact frame and membership')
                    frame=next((f for f in record['frames'] if f['index']==index),None)
                    if frame is None or ('seconds' in spec and frame['seconds']!=spec['seconds']):raise ValueError('That sample has changed; refresh the source')
                    members={k:m for k,m in members.items() if not(k[0]==source and k[1]==index)}
                    if included:
                        associated=list(dict.fromkeys([*associated,source]))
                        m=self._member(source,frame);members[self._member_key(m)]=m
                else:
                    mode=spec.get('mode')
                    if mode not in ('selected','all','clear'):raise ValueError('Choose selected frames, all frames or clear this source')
                    if mode=='clear':members={k:m for k,m in members.items() if k[0]!=source}
                    else:
                        associated=list(dict.fromkeys([*associated,source]))
                        frames=[f for f in record['frames'] if mode=='all' or f['selected']]
                        indices={f['index'] for f in frames}
                        # An explicit addition selects the actual current sample.
                        members={k:m for k,m in members.items() if not(k[0]==source and k[1] in indices)}
                        for frame in frames:
                            m=self._member(source,frame);members[self._member_key(m)]=m
            group['sources']=associated;group['members']=list(members.values());write_json(self.groups_path,groups)
            return self._group_view(group,available)

    def require_group_dataset(self,key,dataset):
        with self.lock:
            group=self._group(self._groups(),key)
            if dataset not in group['datasets']:raise ValueError('Choose a prepared dataset belonging to this training group')

    def listing(self):
        with self.lock:
            records=self._records();self._recover_group_uploads(records);available=self._available(records)
            return dict(sources=[r for _,r in records],chunkBytes=CHUNK,captionSettings=self.caption_settings(),
                        groups=[self._group_view(g,available) for g in self._groups()],
                        datasets=[dict(json.loads(p.read_text()),preparedAt=p.stat().st_mtime) for p in sorted(self.datasets.glob('*/manifest.json'),key=lambda v:v.stat().st_mtime)])

    @staticmethod
    def _upload_file(path,record):return path/('photos' if record.get('kind')=='photos' else 'video')

    def start(self,spec):
        name=spec.get('name'); fingerprint=spec.get('fingerprint')
        size=spec.get('size'); kind=spec.get('kind','video'); count=spec.get('samples',24); parts=[]
        if kind not in ('video','photos'):raise ValueError('Choose a video or set of photos')
        if kind=='photos':
            parts=spec.get('files')
            if not isinstance(parts,list) or not parts:raise ValueError('Choose photos to upload')
            normalized=[]
            for part in parts:
                if not isinstance(part,dict) or not isinstance(part.get('name'),str) or not part['name'] or type(part.get('size'))!=int or part['size']<=0:
                    raise ValueError('Invalid photo upload metadata')
                normalized.append(dict(name=Path(part['name']).name,size=part['size']))
            parts=normalized
            if size!=sum(x['size'] for x in parts):raise ValueError('Photo set byte count does not match its files')
            count=len(parts)
        if not isinstance(name,str) or not name or type(size)!=int or size<=0 or type(count)!=int or count<=0:
            raise ValueError('A nonempty training source and positive sample count are required')
        if not isinstance(fingerprint,str) or not re.fullmatch('[a-f0-9]{64}',fingerprint):
            raise ValueError('File fingerprint required')
        with self.lock:
            group_id=spec.get('group')
            if group_id is not None:self._group(self._groups(),group_id)
            for path,rec in self._records():
                if rec['fingerprint']==fingerprint and rec['size']==size and rec.get('kind','video')==kind and (kind!='photos' or rec.get('files')==parts):
                    actual=self._upload_file(path,rec).stat().st_size
                    if rec['status']=='uploading' and actual!=rec['received']:
                        rec['received']=actual
                        if actual==size: rec['status']='queued'
                        self._write(path,rec); self._start_worker()
                    if group_id is not None:self._admit_group_upload(group_id,rec)
                    return rec
            if size>shutil.disk_usage(self.root).free: raise ValueError('Not enough local disk space for the training source')
            key=uuid.uuid4().hex; path=self.sources/key; path.mkdir(mode=0o700)
            rec=dict(id=key,name=Path(name).name,size=size,fingerprint=fingerprint,samples=count,
                     received=0,status='uploading',frames=[],kind=kind)
            if kind=='photos':rec['files']=parts
            self._upload_file(path,rec).touch(mode=0o600)
            self._write(path,rec)
            if group_id is not None:self._admit_group_upload(group_id,rec)
            return rec

    def chunk(self,key,offset,encoded):
        try: raw=base64.b64decode(encoded,validate=True)
        except (TypeError,ValueError): raise ValueError('Invalid upload bytes')
        if not 0<len(raw)<=CHUNK: raise ValueError('Invalid chunk length')
        with self.lock:
            p=self._folder(key); rec=self._read(p); video=self._upload_file(p,rec)
            actual=video.stat().st_size
            if offset<0 or offset+len(raw)>rec['size']: raise ValueError('Invalid upload offset')
            if offset<actual:
                with video.open('rb') as f:
                    f.seek(offset)
                    if offset+len(raw)>actual or f.read(len(raw))!=raw: raise ValueError('Upload conflict; select the original file')
            elif offset==actual and rec['status']=='uploading':
                with video.open('ab') as f:
                    f.write(raw); f.flush(); os.fsync(f.fileno())
            else: raise ValueError('Resume from the recorded offset')
            rec['received']=video.stat().st_size
            if rec['received']==rec['size'] and rec['status']=='uploading': rec['status']='queued'
            self._write(p,rec)
            self._start_worker()
            return rec

    def _start_worker(self):
        if self.worker and self.worker.is_alive(): return
        self.worker=threading.Thread(target=self._work,daemon=True,name='mflux-sampling')
        self.worker.start()

    def retry(self,key,spec):
        count=spec.get('samples')
        with self.lock:
            p=self._folder(key); rec=self._read(p)
            if rec['status'] not in ('error','ready'): raise ValueError('Wait for upload or processing to complete')
            if rec.get('kind')=='photos':
                count=len(rec['files'])
                if not rec.get('photoErrors') and rec['status']=='ready':return rec
            elif type(count)!=int or count<=0: raise ValueError('Positive sample count required')
            if (rec.get('captionJob') or {}).get('status') in ('queued','running') or (rec.get('captionJob') or {}).get('current') is not None or (rec.get('captionJob') or {}).get('remoteCurrent') is not None:
                raise ValueError('Captioning is using these sampled frames')
            if rec.get('kind')!='photos':rec.pop('captionJob',None)
            rec.update(samples=count,status='queued',error=None)
            self._write(p,rec); self._start_worker()
            return rec

    def _work(self):
        # A single CPU sampler; a restart resumes a pending source.
        while True:
            with self.lock:
                item=next(((p,r) for p,r in self._records() if r['status'] in ('queued','sampling')),None)
                if item is None:
                    self.worker=None
                    return
                path,rec=item
                rec.update(status='sampling',progress=0,error=None)
                self._write(path,rec)
            try:
                if rec.get('kind')=='photos':self._sample_photos(path,rec)
                else:self._sample(path,rec)
            except Exception as error:
                with self.lock:
                    current=self._read(path)
                    current.update(status='error',error=str(error))
                    self._write(path,current)

    def _sample_photos(self,p,r):
        """Each uploaded photo becomes one selectable frame; retain all original bytes."""
        from PIL import Image,ImageOps,ImageFilter,ImageStat
        import tempfile
        frame_dir=p/'frames';frame_dir.mkdir(mode=0o700,exist_ok=True)
        current={f['index']:f for f in r.get('frames',[])}
        frames=[];errors=[];count=len(r['files'])
        with self._upload_file(p,r).open('rb') as data:
            offset=0
            for i,part in enumerate(r['files']):
                data.seek(offset);offset+=part['size']
                if i in current and (frame_dir/f'{i}.jpg').is_file() and (frame_dir/f'{i}-preview.jpg').is_file():
                    frames.append(current[i])
                else:
                    try:
                        # Spool one original photo at a time; no whole-set RAM copy.
                        with tempfile.TemporaryDirectory(dir=p) as t:
                            t=Path(t);source=t/'photo';remaining=part['size']
                            with source.open('wb') as out:
                                while remaining:
                                    chunk=data.read(min(1024*1024,remaining))
                                    if not chunk:raise ValueError('Incomplete photo bytes')
                                    out.write(chunk);remaining-=len(chunk)
                            try:
                                with Image.open(source) as original:
                                    im=ImageOps.exif_transpose(original).convert('RGB')
                            except (OSError,ValueError):
                                # macOS supports additional still formats such as HEIF.
                                converted=t/'decoded.jpg'
                                subprocess.run(['/usr/bin/sips','-s','format','jpeg',str(source),'--out',str(converted)],check=True,capture_output=True)
                                with Image.open(converted) as original: im=ImageOps.exif_transpose(original).convert('RGB')
                            im.save(t/'frame.jpg',quality=95)
                            preview=im.copy();preview.thumbnail((360,360));preview.save(t/'preview.jpg',quality=82)
                            score=ImageStat.Stat(preview.convert('L').filter(ImageFilter.FIND_EDGES)).var[0]
                            os.replace(t/'frame.jpg',frame_dir/f'{i}.jpg');os.replace(t/'preview.jpg',frame_dir/f'{i}-preview.jpg')
                            frames.append(dict(index=i,seconds=0.0,name=part['name'],sharpness=round(score,2),selected=True,caption='',rotation=0))
                    except (OSError,ValueError,subprocess.SubprocessError) as error:
                        errors.append(dict(index=i,name=part['name'],error='Could not decode this photo: '+type(error).__name__))
                with self.lock:
                    r.update(status='sampling',progress=i+1,total=count,frames=frames+[f for index,f in current.items() if index>i],photoErrors=errors)
                    self._write(p,r)
        with self.lock:
            r.update(status='ready' if frames else 'error',frames=frames,progress=count,total=count,photoErrors=errors,error=None if frames else 'No decodable photos')
            self._write(p,r)
            try:self._recover_group_uploads([(p,r)])
            except OSError:pass  # Durable pending receipt is reconciled on the next listing.

    def _sample(self,p,r):
        from PIL import Image,ImageFilter,ImageStat
        def common(name):
            return [binary(name),'-v','error','-protocol_whitelist','file,pipe','-format_whitelist',FORMATS]
        video=p/'video'
        probe=subprocess.run(common('ffprobe')+['-select_streams','v:0','-show_streams','-show_format','-of','json',str(video)],capture_output=True,check=True)
        info=json.loads(probe.stdout)
        if not info.get('streams'): raise ValueError('No video stream found')
        stream=info['streams'][0]
        duration=float(stream.get('duration') or info['format'].get('duration') or 0)
        if not math.isfinite(duration) or duration<=0: raise ValueError('Video duration unavailable')
        try: fps=float(Fraction(stream.get('avg_frame_rate','0/1')))
        except (ValueError,ZeroDivisionError): fps=0
        count=min(r['samples'],max(1,int(duration*fps))) if fps>0 else r['samples']
        frame_dir=p/'frames'; frame_dir.mkdir(mode=0o700,exist_ok=True)
        stage=p/'sampling'; stage.mkdir(mode=0o700,exist_ok=True)
        def extract(t,target,small):
            args=common('ffmpeg')+['-nostdin','-y','-threads','1','-ss',str(t),'-i',str(video),'-map','0:v:0','-frames:v','1']
            if small: args+=['-vf','scale=256:256:force_original_aspect_ratio=decrease']
            args+=['-an','-threads','1','-q:v','2',str(target)]
            target.unlink(missing_ok=True)
            subprocess.run(args,check=True,capture_output=True)
            return target.is_file()
        frames=[]
        for i in range(count):
            best=None
            for j in (0.2,0.5,0.8):
                t=duration*(i+j)/count; image=stage/'candidate.jpg'
                if not extract(t,image,True): continue
                with Image.open(image) as im:
                    score=ImageStat.Stat(im.convert('L').filter(ImageFilter.FIND_EDGES)).var[0]
                if best is None or score>best[0]:best=(score,t)
            if best is not None:
                score,t=best; target=stage/f'{i}.jpg'
                if extract(t,target,False):
                    preview=stage/f'{i}-preview.jpg'
                    with Image.open(target) as im:
                        im.thumbnail((360,360)); im.save(preview,quality=82)
                    frames.append(dict(index=i,seconds=round(t,3),sharpness=round(score,2),selected=True,caption='',rotation=0))
            with self.lock:
                self._write(p,dict(r,progress=i+1,status='sampling',total=count))
        if not frames: raise ValueError('No decodable video frames')
        with self.lock:
            for frame in frames:
                i=frame['index']
                for name in (f'{i}.jpg',f'{i}-preview.jpg'):
                    os.replace(stage/name,frame_dir/name)
            r.update(status='ready',frames=frames,progress=count,total=count,duration=duration,error=None)
            self._write(p,r)
            try:self._recover_group_uploads([(p,r)])
            except OSError:pass  # Durable pending receipt is reconciled on the next listing.
        shutil.rmtree(stage)

    def preview(self,key,index):
        with self.lock:
            path=self._folder(key); record=self._read(path)
            frame=next((f for f in record['frames'] if f['index']==index),None)
            if frame is None:raise ValueError('Frame not found')
            return self._oriented(path/'frames'/f'{index}-preview.jpg',frame.get('rotation',0))

    def edit(self,key,index,spec):
        with self.lock:
            p=self._folder(key); r=self._read(p)
            if r['status']!='ready': raise ValueError('Sampling not complete')
            frame=next((f for f in r['frames'] if f['index']==index),None)
            if frame is None: raise ValueError('Frame not found')
            if 'selected' in spec:
                if type(spec['selected'])!=bool: raise ValueError('Invalid selection')
                frame['selected']=spec['selected']
                if not frame['selected']:
                    job=r.get('captionJob') or {}
                    if job.get('status') in ('queued','running','paused'):
                        pending=job.get('pending',[])
                        remaining=[item for item in pending if item['index']!=index]
                        job['skipped']+=len(pending)-len(remaining)
                        job['pending']=remaining
                        if not remaining and job.get('current') is None and job.get('remoteCurrent') is None:job['status']='complete'
            if 'rotation' in spec:
                angle=spec['rotation']
                if type(angle)!=int or angle%90: raise ValueError('Rotation must use 90-degree increments')
                frame['rotation']=angle%360
            if 'caption' in spec:
                if not isinstance(spec['caption'],str): raise ValueError('Invalid caption')
                frame['caption']=spec['caption']
            self._write(p,r)
            return frame

    @staticmethod
    def _oriented(path,rotation):
        if not rotation:return path.read_bytes()
        from PIL import Image
        with Image.open(path) as im:
            output=io.BytesIO()
            im.rotate(-rotation,expand=True).convert('RGB').save(output,format='JPEG',quality=95)
            return output.getvalue()

    def context(self,key,spec):
        text=spec.get('context')
        if not isinstance(text,str):raise ValueError('Video context must be text')
        with self.lock:
            path=self._folder(key);record=self._read(path)
            record['captionContext']=text;self._write(path,record)
            return {'context':text}

    def caption_settings(self):
        with self.lock:
            saved=json.loads(self.caption_settings_path.read_text()) if self.caption_settings_path.exists() else {}
            return dict(prompt=saved.get("prompt",DEFAULT_CAPTION_PROMPT),defaultPrompt=DEFAULT_CAPTION_PROMPT)

    def save_caption_prompt(self,spec):
        prompt=spec.get("prompt")
        if not isinstance(prompt,str):raise ValueError("Caption prompt must be text")
        with self.lock:
            write_json(self.caption_settings_path,dict(prompt=prompt))
            return self.caption_settings()

    def recaption_all(self,spec):
        """Durably queue exactly the currently selected frames; replace only on success."""
        if self.captioner is None:raise ValueError("Local vision captioning is unavailable")
        request=spec.get("requestId")
        if not isinstance(request,str) or not ID.fullmatch(request):raise ValueError("Invalid recaption request ID")
        with self.lock:
            receipt_path=self.recaption_receipts/(request+".json")
            if receipt_path.exists():
                receipt=json.loads(receipt_path.read_text())
                if receipt.get("status")=="complete":return receipt
            else:
                prompt=self.caption_settings()["prompt"]
                plan=[]
                for path,r in self._records():
                    if r["status"]!="ready":continue
                    items=[dict(index=f["index"],rotation=f.get("rotation",0),expectedCaption=f.get("caption","")) for f in r["frames"] if f["selected"]]
                    if not items:continue
                    plan.append(dict(source=r["id"],job=hashlib.sha256((request+":"+r["id"]).encode()).hexdigest()[:32],items=items))
                receipt=dict(id=request,status="queuing",prompt=prompt,plan=plan,accepted=[],sourceCount=len(plan),videoCount=len(plan),frameCount=sum(len(x["items"]) for x in plan))
                write_json(receipt_path,receipt)
            for entry in receipt["plan"]:
                if entry["source"] in receipt["accepted"]:continue
                path=self._folder(entry["source"]);r=self._read(path);prior=r.get("captionJob") or {}
                if prior.get("id")!=entry["job"]:
                    priority=bool(prior.get("priority")) and prior.get("status") in ("queued","running","paused")
                    pending=entry["items"]
                    r["captionJob"]=dict(id=entry["job"],status="queued" if pending else "complete",
                        recaption=True,requestId=request,prompt=receipt["prompt"],pending=pending,total=len(pending),completed=0,skipped=0,errors=[],priority=priority)
                    self._write(path,r)
                receipt["accepted"].append(entry["source"]);write_json(receipt_path,receipt)
            receipt.update(status="complete")
            # After the queue is durably accepted, the request receipt needs only
            # counts and identity. Existing captions remain in their own records.
            receipt.pop("plan",None);receipt.pop("prompt",None)
            write_json(receipt_path,receipt);self._start_caption_worker()
            return receipt

    def describe(self,key):
        if self.captioner is None:raise ValueError('Local vision captioning is unavailable')
        with self.lock:
            path=self._folder(key);r=self._read(path)
            if r['status']!='ready':raise ValueError('Sampling not complete')
            job=r.get('captionJob') or {}
            if job.get('status') in ('queued','running','paused'):
                # Start/update is one atomic operation, safe to retry after an uncertain receipt.
                return self.caption_control(key,dict(paused=False))
            # A deliberate owner click snapshots the selected empty captions.
            # Later deselection, manual editing or rotation invalidates only
            # that frame's stale result, never unrelated frames.
            items=[dict(index=f['index'],rotation=f.get('rotation',0))
                   for f in r['frames'] if f['selected'] and not f['caption'].strip()]
            job=dict(id=uuid.uuid4().hex,status='queued' if items else 'complete',
                     pending=items,total=len(items),completed=0,skipped=0,errors=[],prompt=self.caption_settings()['prompt'])
            r['captionJob']=job;self._write(path,r);self._start_caption_worker()
            return job

    def caption_priority(self,key,spec):
        enabled=spec.get('enabled')
        if type(enabled)!=bool:raise ValueError('Specify caption priority')
        with self.lock:
            path=self._folder(key);r=self._read(path);job=r.get('captionJob') or {}
            if job.get('status') not in ('queued','running','paused'):raise ValueError('No unfinished caption batch')
            job['priority']=enabled;self._write(path,r)
            return job

    def caption_control(self,key,spec):
        paused=spec.get('paused')
        if type(paused)!=bool:raise ValueError('Specify whether to pause')
        with self.lock:
            path=self._folder(key);r=self._read(path);job=r.get('captionJob') or {}
            if job.get('status') not in ('queued','running','paused'):
                raise ValueError('No unfinished caption batch')
            if paused:
                job['status']='paused'
            else:
                # Rebuild only from the currently selected blank frames.
                # A cleared result is eligible again, even if it appeared
                # earlier in this batch. Kept captions are never rewritten.
                current=job.get('current');remotes=set(job.get('remoteCurrents',[]));remote=job.get('remoteCurrent');prior=job.get('pending',[])
                if remote is not None:remotes.add(remote)
                active_indices={current,*remotes}
                if job.get('recaption'):
                    selected={f['index'] for f in r['frames'] if f['selected']}
                    pending=[x for x in prior if x['index'] in selected]
                else:
                    pending=[dict(index=f['index'],rotation=f.get('rotation',0)) for f in r['frames']
                             if f['selected'] and not f['caption'].strip() and f['index'] not in active_indices]
                    active=[x for x in prior if x['index'] in active_indices]
                    pending=active+pending
                job['pending']=pending
                retry_indices={x['index'] for x in pending}
                previous=[x for x in job['errors'] if x['index'] in retry_indices]
                if previous:job.setdefault('previousErrors',[]).extend(previous)
                job['errors']=[x for x in job['errors'] if x['index'] not in retry_indices]
                job['total']=job['completed']+job['skipped']+len(job['errors'])+len(pending)
                job['status']='running' if current is not None or remotes else ('queued' if pending else 'complete')
            self._write(path,r);self._start_caption_worker()
            return job

    def _recover_caption_jobs(self):
        # A newly constructed library has no in-process caption inference.
        # The durable pending list, not the old current marker, controls resume.
        for path,r in self._records():
            job=r.get('captionJob') or {}
            if job.get('status') not in ('queued','running','paused'):continue
            had_current='current' in job or 'remoteCurrent' in job or 'remoteCurrents' in job;job.pop('current',None);job.pop('remoteCurrent',None);job.pop('remoteCurrents',None)
            selected={f['index'] for f in r['frames'] if f['selected']}
            old=job.get('pending',[])
            pending=[x for x in old if x['index'] in selected]
            job['pending']=pending;job['skipped']+=len(old)-len(pending)
            retry_indices={x['index'] for x in pending}
            previous=[x for x in job['errors'] if x['index'] in retry_indices]
            if previous:
                job.setdefault('previousErrors',[]).extend(previous);job['errors']=[x for x in job['errors'] if x['index'] not in retry_indices]
                job['total']=job['completed']+job['skipped']+len(job['errors'])+len(pending)
            if not pending:job['status']='complete'
            elif job.get('status')=='running':job['status']='queued'
            if had_current or pending!=old or job['status'] in ('complete','queued'):self._write(path,r)

    def _start_caption_worker(self):
        if self.caption_stop.is_set() or self.captioner is None or (self.caption_worker and self.caption_worker.is_alive()):return
        self.caption_worker=threading.Thread(target=self._caption_work,daemon=True,name='mflux-captions')
        self.caption_worker.start()

    @staticmethod
    def _caption_valid(frame,item):
        if frame is None or not frame['selected'] or frame.get('rotation',0)!=item['rotation']:return False
        return frame['caption']==item['expectedCaption'] if 'expectedCaption' in item else not frame['caption'].strip()

    def claim_caption(self,worker,allowed=None):
        """Reserve one exact pending frame, without removing durable work."""
        with self.lock:
            if self.caption_stop.is_set():return None
            ready=[(p,r) for p,r in self._records() if r['status']=='ready' and (r.get('captionJob') or {}).get('status') in ('queued','running')]
            ready.sort(key=lambda x:not x[1]['captionJob'].get('priority'))
            for path,r in ready:
                job=r['captionJob']
                if not job['pending']:
                    job['status']='complete';self._write(path,r);continue
                item=next((i for i in job['pending'] if (path.name,job['id'],i['index']) not in self._caption_claims and (allowed is None or allowed.get((path.name,job['id'],i['index']))==i)),None)
                if item is None:continue
                index=item['index'];key=(path.name,job['id'],index);claim=dict(key=key,item=dict(item),worker=worker,token=uuid.uuid4().hex)
                self._caption_claims[key]=(worker,claim['token'])
                job['status']='running'
                if worker=='local':job['current']=index
                else:
                    current=set(job.get('remoteCurrents',[]))
                    if job.get('remoteCurrent') is not None:current.add(job['remoteCurrent'])
                    current.add(index);job['remoteCurrents']=sorted(current);job['remoteCurrent']=job['remoteCurrents'][0]
                self._write(path,r)
                frame=next((f for f in r['frames'] if f['index']==index),None)
                claim.update(eligible=self._caption_valid(frame,item),context=r.get('captionContext',''),
                             prompt=job['prompt'] if 'prompt' in job else self.caption_settings()['prompt'],image=None,error=None)
                if claim['eligible']:
                    try:claim['image']=self._oriented(path/'frames'/f'{index}.jpg',item['rotation'])
                    except Exception as exc:claim['error']=type(exc).__name__
                return claim
            return None

    def finish_caption(self,claim,label=None,error=None,*,retry=False):
        """Commit only the original selected/rotated, unchanged-caption item."""
        key=claim['key'];source,job_id,index=key
        with self.lock:
            if self._caption_claims.get(key)!=(claim['worker'],claim['token']):return False
            self._caption_claims.pop(key)
            path=self._folder(source);r=self._read(path);latest=r.get('captionJob') or {}
            if latest.get('id')!=job_id:return False
            if claim['worker']=='local':
                if latest.get('current')==index:latest.pop('current',None)
            else:
                current=set(latest.get('remoteCurrents',[]))
                if latest.get('remoteCurrent') is not None:current.add(latest['remoteCurrent'])
                current.discard(index)
                if current:latest['remoteCurrents']=sorted(current);latest['remoteCurrent']=latest['remoteCurrents'][0]
                else:latest.pop('remoteCurrent',None);latest.pop('remoteCurrents',None)
            frame=next((f for f in r['frames'] if f['index']==index),None)
            queued=next((x for x in latest['pending'] if x==claim['item']),None)
            saved=False
            if queued and not retry:
                if not claim['eligible'] or not self._caption_valid(frame,claim['item']):latest['skipped']+=1
                elif error:latest['errors'].append(dict(index=index,error=error))
                else:
                    frame['caption']=label;latest['completed']+=1;saved=True
                latest['pending']=[x for x in latest['pending'] if x['index']!=index]
            if not latest['pending']:latest['status']='complete'
            self._write(path,r)
            if claim['worker']!='local':self._start_caption_worker()
            return saved

    def _caption_work(self):
        while True:
            with self.lock:
                claim=self.claim_caption('local')
                if claim is None:self.caption_worker=None;return
            label=None;error=claim['error']
            if claim['eligible'] and not error:
                with self.lock:self._active_caption=claim['key'][:2]
                try:
                    label=self.captioner(claim['image'],claim['context'],claim['prompt']).strip()
                    if not label:raise ValueError('Empty caption')
                except Exception as exc:error=type(exc).__name__+': '+str(exc)
                finally:
                    with self.lock:self._active_caption=None
            self.finish_caption(claim,label,error,retry=bool(error and self.caption_stop.is_set()))

    def prepare(self,spec):
        trigger=spec.get('trigger','')
        if not isinstance(trigger,str): raise ValueError('Invalid trigger')
        with self.lock:
            group_id=spec.get('group');groups=self._groups();group=None
            if group_id is not None:
                group=self._group(groups,group_id)
                available=self._available()
                keys={self._member_key(m) for m in group['members']}
                missing=keys-available.keys()
                if missing:raise ValueError(f'{len(missing)} group samples are unavailable; restore them or remove the unavailable memberships')
                selected=[row for key,row in available.items() if key in keys]
            else:
                # Older API callers retain the original source selection
                # workflow. The owner UI explicitly chooses a group.
                selected=[(p,r,f) for p,r in self._records() if r['status']=='ready'
                          for f in r['frames'] if f['selected']]
            if not selected:raise ValueError('Select at least one frame')
            manifest=[dict(source=r['id'],index=f['index'],seconds=f['seconds'],rotation=f.get('rotation',0),caption=', '.join(v for v in (trigger.strip(),f['caption'].strip()) if v)) for p,r,f in selected]
            key=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()[:32]
            dataset=self.datasets/key
            if (dataset/'manifest.json').is_file():
                # A prepared dataset is immutable, including its names,
                # captions and identity. A group merely links to this snapshot.
                record=self._dataset(key)
                if group is not None and key not in group['datasets']:
                    group['datasets'].append(key);write_json(self.groups_path,groups)
                return record
            dataset.mkdir(mode=0o700,exist_ok=True)
            for item,(p,r,f) in zip(manifest,selected):
                name=r['id']+'_'+str(f['index'])
                dst=dataset/(name+'.jpg')
                if not dst.exists():
                    source=p/'frames'/f"{f['index']}.jpg"
                    if item['rotation']:dst.write_bytes(self._oriented(source,item['rotation']))
                    else:os.link(source,dst)
                (dataset/(name+'.txt')).write_text(item['caption'])
                item['image']=name+'.jpg'
            record=dict(id=key,path=str(dataset),count=len(manifest),trigger=trigger,frames=manifest)
            write_json(dataset/'manifest.json',record)
            if group is not None and key not in group['datasets']:
                group['datasets'].append(key);write_json(self.groups_path,groups)
            return record
