import sqlite3
import unittest

import resident_experience as history
import resident_nova as nova
import resident_progress as progress
import sensenova_episode as episode


class ScrollFeedbackTest(unittest.TestCase):
    def test_exact_historic_region_survives_projection_without_granting_effect(self):
        db=sqlite3.connect(":memory:")
        db.execute("CREATE TABLE vault_notes(id INTEGER,title TEXT,body TEXT,stamp REAL,kind TEXT,archived INTEGER)")
        history.initialize(db,{})
        params=dict(x=500,y=345,x2=500,y2=747)
        region=dict(regionId="a"*64,fingerDirection="down",regionBounds=[0,144,1000,948])
        mapping=dict(source="measured-scroll-region",**region)
        row=dict(operation="native1",goalId="g",goalRevision=17,action="phone",target="swipe",
                 parameters=params,localization="measured-scroll-region",executed=True,
                 confidence="input accepted",status="input-accepted",effect="unknown",ordinal=1)
        historic=dict(kind="action result",**{k:row[k] for k in ("operation","goalId",
                  "goalRevision","action","target","parameters")},visualMapping=mapping)
        history.put(db,historic)
        # Same native operation identifier but different goal provenance is not
        # an admissible method receipt. Neither is a raw visually localized swipe.
        history.put(db,dict(historic,goalId="other",
                           visualMapping=dict(mapping,fingerDirection="up")))
        raw=dict(row,operation="native2",ordinal=2,localization="model-box")
        goal=dict(id="g",revision=17,goal="Browse relevant results",outcomes=2,
                  state="active",recent=[row,raw])
        evidence=dict(kind="device observation",operation="native1",
                      status="effect not established before subsequent input",changed=[])
        mind=dict(novaGoal=goal,observations=[evidence])
        projected=nova._results(mind,{},db)
        self.assertEqual(projected[0]["scrollRegion"],region)
        self.assertNotIn("scrollRegion",row)
        self.assertNotIn("scrollRegion",projected[1])
        feedback=nova._feedback(projected)
        self.assertEqual(feedback[0]["scrollRegion"],region)
        self.assertEqual(feedback[0]["effect"],"unknown")
        self.assertEqual(feedback[0]["device"]["status"],evidence["status"])
        self.assertIsNone(nova._scroll_feedback(dict(mapping,source="model-box")))
        self.assertEqual(episode.resident_attempt(dict(revision=17,steps=feedback[:1]))["scrollRegion"],region)


if __name__=="__main__":
    unittest.main()
