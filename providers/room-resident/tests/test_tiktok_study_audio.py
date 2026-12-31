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
