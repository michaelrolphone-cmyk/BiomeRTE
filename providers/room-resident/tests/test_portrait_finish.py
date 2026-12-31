"""Per-movie shader continuity and cosmetic coverage."""
import tempfile
import unittest
from pathlib import Path
from cycles_batch import portrait_finish


class Finish(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_uninterrupted_and_resumed_movies_agree(self):
        plan = dict(frames=48, renderProfile='v2', resume=0,
                    state=dict(makeup='coral', makeupLayers=dict(lips=dict(amount=.23))))
        self.assertEqual(portrait_finish(self.root, plan), .23)
        plan['resume'] = 27
        self.assertEqual(portrait_finish(self.root, plan), .23)

    def test_existing_partial_movie_keeps_original_shaders(self):
        self.assertIsNone(portrait_finish(self.root,dict(frames=6,resume=3,renderProfile='v2')))
        for count in (0,3):
            self.assertIsNone(portrait_finish(self.root,dict(frames=6,resume=count)))
        self.assertFalse(list(self.root.iterdir()))

    def test_photos_respect_removal_and_saved_pigment(self):
        for state,expected in [({},0.),(dict(makeup='coral'),.58),(dict(makeup='berry'),.66),
                               (dict(makeup='berry',makeupLayers={'lips':{'amount':0}}),0.)]:
            self.assertEqual(portrait_finish(self.root,dict(frames=1,state=state)),expected)
        self.assertFalse(list(self.root.iterdir()))
