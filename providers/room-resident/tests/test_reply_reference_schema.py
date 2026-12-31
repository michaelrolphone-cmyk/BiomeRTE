"""Reply references are exact observed incoming Room identities."""
import unittest
from sensenova_manual import _validate
import resident_interface as interface
import resident_turns as turns

def row(mid,sender,channel='room'):
    return dict(id=mid, **{'from':sender}, author=sender,channel=channel,text='neutral fixture')

def operation_schema(obs):
    schema=interface.schema({'room_message':[],'wait':[]},obs)
    # Without delegate the existing ordinary envelope is used.
    return schema

class ReplyReferenceSchema(unittest.TestCase):
    def valid(self,schema,operation):
        _validate({'operation':operation},schema,schema.get('$defs',{}))
    def test_archived_6759_id_shape(self):
        # Actual archive: only owner message 1 eligible. Resident message 4
        # and semantic attention event 4732 were not incoming message IDs.
        obs={'conversation':[row(1,'owner'),row(4,'resident')],
             'spatialAttention':{'regions':[{'eventId':4732}]}}
        schema=operation_schema(obs)
        self.assertEqual(turns.eligible_reply_ids(obs),[1])
        self.valid(schema,{'action':'room_message','text':'neutral','replyToMessageIds':[1]})
        self.valid(schema,{'action':'room_message','text':'new conversation'})
        for links in ([4732],[4],[1,1],[4732]*3134):
            with self.subTest(links=links[:3]),self.assertRaises(ValueError):
                self.valid(schema,{'action':'room_message','text':'neutral','replyToMessageIds':links})
        with self.assertRaises(ValueError):turns.reply_ids(obs,[4732])
    def test_measured_cardinality_and_exact_identities(self):
        obs={'incomingMessages':[row(100,'owner'),row(400,'coach')],
             'roomTurnMessages':[row(100,'owner'),row(982,'owner')],
             'conversation':[row(100,'owner'),row(7,'resident'),row(33,'external','android'),row(999,'coach','android')]}
        schema=operation_schema(obs)
        self.assertEqual(turns.eligible_reply_ids(obs),[100,400,982])
        for links in ([100],[400,982],[982,100,400],[]):
            self.valid(schema,{'action':'room_message','text':'neutral','replyToMessageIds':links})
        for links in ([7],[33],[999],[777],[100,400,982,100]):
            with self.subTest(links=links),self.assertRaises(ValueError):
                self.valid(schema,{'action':'room_message','text':'neutral','replyToMessageIds':links})
        self.assertEqual(turns.reply_ids(obs,[100,100,400]),[100,400])
        self.valid(schema,{'action':'wait'})
    def test_empty_observation_preserves_unlinked_speech(self):
        obs={'conversation':[row(4,'resident')]}
        schema=operation_schema(obs)
        self.assertEqual(turns.eligible_reply_ids(obs),[])
        self.valid(schema,{'action':'room_message','text':'new conversation'})
        with self.assertRaises(ValueError):
            self.valid(schema,{'action':'room_message','text':'neutral','replyToMessageIds':[4]})
        self.assertEqual(turns.reply_ids(obs,None),[])
