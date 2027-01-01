import socket, struct, unittest
from tiktok_study_audio import _header, _speech_spans

class SpeechTests(unittest.TestCase):
    def test_exact_uid_and_format(self):
        a,b=socket.socketpair()
        try:
            b.sendall(struct.pack(">IIIIq",0x52534131,10001,48000,1,123))
            self.assertEqual(_header(a,10001),123)
            b.sendall(struct.pack(">IIIIq",0x52534131,10002,48000,1,123))
            with self.assertRaises(ValueError):_header(a,10001)
        finally:a.close();b.close()
    def test_music_and_unknown_excluded_not_transcribed(self):
        def w(start,*scores):
            return dict(start=start,duration=1,labels=[dict(label=k,confidence=v) for k,v in scores])
        self.assertEqual(_speech_spans([w(0,("music",.99)),w(1,("singing",.99))]),[])
        self.assertEqual(_speech_spans([w(0,("speech",.98),("music",.7))]),[])
        self.assertEqual(_speech_spans([w(0,("speech",.98)),w(.5,("speech",.98)),w(1,("music",.98))]),[(0,1)])

class SpeechFactTests(unittest.TestCase):
    def test_source_bound_projection_has_no_words(self):
        import json
        from tiktok_study_notes import _speech_source,_interpret_speech
        from unittest.mock import patch
        ident="a"*64
        row=dict(status="speech",source="app-uid-media-playback/local-asr",
                 timing="host-receive estimate; not exact media timestamps",identity=ident,
                 started=101,ended=104,pcmDurationSeconds=3,
                 segments=[dict(startSeconds=.2,endSeconds=2,text="These original words are never retained verbatim in facts")])
        item=dict(audio=row,audioIdentity=ident,capturedAt=100,audioClipEnd=105)
        meta,transient=_speech_source(item,"posts")
        self.assertEqual(meta["status"],"speech")
        self.assertEqual(meta["clipOffsetSeconds"],1)
        self.assertNotIn("original words",json.dumps(meta))
        with patch("tiktok_study_notes._ask",return_value=dict(
                speechSummary="Someone discusses retaining only meaning.",expression="")):
            out=_interpret_speech(None,lambda:None,{},("expression",),meta,transient)
        self.assertEqual(out["interpretation"],"available")
        self.assertNotIn("original words",json.dumps(out))
        with patch("tiktok_study_notes._ask",return_value=dict(
                speechSummary=row["segments"][0]["text"],expression="")):
            fresh,transient=_speech_source(item,"posts")
            self.assertEqual(_interpret_speech(None,lambda:None,{},("expression",),fresh,transient)["interpretation"],"unavailable")
        self.assertEqual(_speech_source(dict(item,audioIdentity="b"*64),"posts")[0]["status"],"unavailable")
        self.assertEqual(_speech_source(dict(item,audioClipEnd=102),"posts")[0]["status"],"unavailable")
        self.assertEqual(_speech_source(item,"following")[0]["status"],"not-applicable")


class TempoRestoreTests(unittest.TestCase):
    def test_normal_no_copy_and_double_speed_restores_pcm_duration(self):
        from tiktok_study_audio import _normal_tempo
        import math,array
        raw=array.array("h",(round(12000*math.sin(i*2*math.pi*440/48000)) for i in range(48000))).tobytes()
        self.assertIs(_normal_tempo(raw,1),raw)
        restored=_normal_tempo(raw,2)
        self.assertGreater(len(restored),len(raw)*1.8)
        self.assertLess(len(restored),len(raw)*2.2)
        with self.assertRaises(ValueError):_normal_tempo(raw,1.5)


class NativeSavedVideoTests(unittest.TestCase):
    def test_new_media_must_be_unique_and_complete(self):
        from tiktok_study_audio import NativeSavedVideo
        from unittest.mock import Mock
        store=NativeSavedVideo.__new__(NativeSavedVideo);store.before={11:(0,100)}
        store.rows=Mock(return_value={11:(0,100),12:(1,50)})
        self.assertIsNone(store.new_ready())
        store.rows.return_value={11:(0,100),12:(0,50)}
        self.assertEqual(store.new_ready(),12)
        store.rows.return_value={11:(0,100),12:(0,50),13:(0,100)}
        self.assertIsNone(store.new_ready())
