"""Comment drawer endpoint and gesture tests model the measured Android layout."""
import unittest
from tiktok_study_android import (_comment_exact_coverage,_comment_scroll_points,
                                   _comment_viewport,_comment_first_observed)

REGION={"bounds":[0,402,1000,881],"label":"RecyclerView","nativeActions":["forward","backward"]}
def n(label,x,y,w=130,h=12):
    return dict(label=label,x=x+w//2,y=y+h//2,bounds=[x,y,x+w,y+h])
def ui(*rows):return {"nodes":list(rows)}
def row(author,text,y,x=120):
    return [n(author,x,y),n(text,x,y+15,w=280),n("Reply",x+60,y+29,w=45)]

class CommentDrawer(unittest.TestCase):
    def test_exact_displayed_four_rows_disambiguate_stale_forward(self):
        v=ui(n("4 comments",400,372),*row("Reader A","First words",408),
             *row("Creator","Actual response",480,x=180),
             *row("Reader B","Another comment",700),*row("Reader C","Final comment",800))
        self.assertTrue(_comment_exact_coverage(v,REGION,[]))
        self.assertIn("forward",REGION["nativeActions"])

    def test_partial_comment_count_not_endpoint(self):
        v=ui(n("4 comments",400,372),*row("Reader A","First words",408),
             *row("Creator","Actual response",480,x=180))
        self.assertFalse(_comment_exact_coverage(v,REGION,[]))

    def test_duplicate_native_reply_labels_not_extra_comments(self):
        v=ui(n("3 comments",400,372),*row("Reader A","First words",408))
        v["nodes"].append(n("Reply",250,437,w=45))
        self.assertFalse(_comment_exact_coverage(v,REGION,[]))

    def test_interior_gesture_not_divider(self):
        v=ui(n("4 comments",400,372),*row("Reader A","First words",408),
             *row("Creator","Actual response",480,x=180),*row("Reader B","Last",800))
        points=list(_comment_scroll_points(v,REGION))
        self.assertTrue(points)
        self.assertTrue(all(402<p["y2"]<p["y"]<881 for p in points))
        self.assertTrue(all(0<p["x"]<1000 for p in points))

    def test_content_viewport_not_background_frame(self):
        v=ui(n("4 comments",400,372),*row("Reader A","First words",408))
        self.assertEqual(_comment_viewport(v,REGION),_comment_viewport({**v,"frameSequence":3,"view":"new"},REGION))

    def test_first_marker_requires_visible_message(self):
        v=ui(n("First comment",120,450),n("Reply",180,468))
        self.assertFalse(_comment_first_observed(v,REGION))
        v["nodes"]+= [n("Reader A",120,408),n("First words",120,425)]
        self.assertTrue(_comment_first_observed(v,REGION))
