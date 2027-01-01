"""Thread binding tests using measured, neutral native comment-row layouts."""
import unittest
from tiktok_study_notes import _verified_creator_exchange

def node(label,x,y,w=110,h=15):
    return {"label":label,"bounds":[x,y,x+w,y+h],"x":x+w/2,"y":y+h/2}

def page(*nodes):return {"nodes":list(nodes)}
def parent(author="Reader A",text="Wonderful work",y=140,x=100):
    return [node(author,x,y),node(text,x,y+22,w=190),node("Reply",x+65,y+48,w=36)]
def answer(author="Studio",text="Thank you",y=250,x=180):
    return [node(author,x,y),node("Creator",x+120,y,w=50),node(text,x,y+22,w=190),node("Reply",x+65,y+48,w=36)]
def proposal(**extra):
    return {"parentAuthor":"Reader A","parentText":"Wonderful work","replyAuthor":"Studio",
            "replyText":"Thank you","creatorLabel":"Creator","parentView":0,"replyView":0,
            "tone":"warm","topic":"craft",**extra}
def verify(pages,candidate):
    return _verified_creator_exchange(pages,candidate,"@studio",lambda _:[])

class CreatorThread(unittest.TestCase):
    def test_co_visible_parent_and_nested_creator(self):
        v=verify([page(*parent(),*answer())],proposal())
        self.assertEqual(v,dict(comment="Wonderful work",reply="Thank you",tone="warm",topic="craft"))

    def test_distractor_top_level_parent_is_not_reply_parent(self):
        other=parent("Reader B","Where is the shop?",y=240)
        p=page(*parent(),*other,*answer(y=360))
        self.assertIsNone(verify([p],proposal()))
        self.assertIsNotNone(verify([p],proposal(parentAuthor="Reader B",parentText="Where is the shop?")))

    def test_nested_sibling_preserves_thread(self):
        sibling=parent("Reader C","I agree",y=250,x=180)
        p=page(*parent(),*sibling,*answer(y=360))
        self.assertIsNotNone(verify([p],proposal()))

    def test_badge_from_different_message_does_not_bind_reply(self):
        sibling=answer("Studio","Another response",y=250,x=180)
        counterfeit=parent("Other author","Thank you",y=360,x=180)
        p=page(*parent(),*sibling,*counterfeit)
        self.assertIsNone(verify([p],proposal(replyAuthor="Other author")))

    def test_unrelated_ordered_views_are_not_thread_continuity(self):
        self.assertIsNone(verify([page(*parent()),page(*answer())],proposal(replyView=1)))

    def test_fixed_player_controls_do_not_stitch_unrelated_views(self):
        fixed=[node("Follow",400,80),node("Share",550,80)]
        self.assertIsNone(verify([page(*fixed,*parent()),page(*fixed,*answer())],proposal(replyView=1)))

    def test_actual_overlapping_nested_message_connects_views(self):
        p0=page(*parent(y=150),*parent("Reader C","Shared response",y=450,x=180))
        p1=page(*parent("Reader C","Shared response",y=150,x=180),*answer(y=260))
        self.assertIsNotNone(verify([p0,p1],proposal(replyView=1)))

    def test_cross_view_intervening_parent_is_not_detached(self):
        p0=page(*parent(y=150),*parent("Reader B","Shared new parent",y=450))
        p1=page(*parent("Reader B","Shared new parent",y=150),*answer(y=260))
        self.assertIsNone(verify([p0,p1],proposal(replyView=1)))
        self.assertIsNotNone(verify([p0,p1],proposal(parentView=1,replyView=1,parentAuthor="Reader B",parentText="Shared new parent")))

if __name__=="__main__":unittest.main()

class ExactCoverageAfterLoading(unittest.TestCase):
    def test_two_overlapping_message_views_cover_four_after_empty_initial_view(self):
        from tiktok_study_android import _comment_exact_layout_total
        from tiktok_study_notes import _comment_layout
        initial=_comment_layout([node("Loading",300,500)])
        a=_comment_layout(parent("A","Alpha",100)+parent("B","Bravo",210)+parent("C","Charlie",320))
        b=_comment_layout(parent("B","Bravo",100)+parent("C","Charlie",210)+parent("D","Delta",320))
        self.assertTrue(_comment_exact_layout_total([initial,a,b],4))
        self.assertFalse(_comment_exact_layout_total([initial,a,b],5))
        self.assertFalse(_comment_exact_layout_total([a,initial,b],4))
