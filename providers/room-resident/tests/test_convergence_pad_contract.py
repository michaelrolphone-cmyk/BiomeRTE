import unittest,articulation
class PadContract(unittest.TestCase):
    def test_actual_epoch_operation_and_monotone_witness(self):
        stock=dict(epoch='epoch',seq=12)
        row=dict(epoch='epoch',op='operation',sequence=12,readings={'right':dict(id='panel',held=True,lost=False,gap=.014,slipM=.000001)})
        actual=articulation._pad_feedback(row,stock,'operation',{})
        self.assertEqual(actual['readings']['right']['id'],'panel')
        self.assertEqual(actual['readings']['right']['slipM'],.000001)
        for update in (dict(sequence=11),dict(epoch='other'),dict(op='other'),dict(readings={'right':dict(id='panel',held=True,lost=True)})):
            self.assertIsNone(articulation._pad_feedback(dict(row,**update),stock,'operation',{}))
        self.assertIsNone(articulation._pad_feedback(row,stock,'operation',dict(padFeedbackCursor=dict(epoch='epoch',sequence=12))))
        self.assertIsNone(articulation._pad_feedback(None,stock,'operation',{}))
