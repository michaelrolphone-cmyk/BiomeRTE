import json, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from probe import fixture_plan, config_for, result_row, RUNS, Window, caption_lengths
class It:
    num_iterations=0
    def __iter__(self):return self
    def __next__(self):
        self.num_iterations+=1
        return NS(data=[1,2])
class Tests(unittest.TestCase):
    def test_fixture_shapes_proportional(self):
        hist={"576x1024":195,"576x560":120,"1242x1223":1}
        rows=fixture_plan(hist)
        self.assertEqual(len(rows),128)
        self.assertEqual(set(rows),{(576,1024),(576,560),(1242,1223)})
        self.assertGreater(rows.count((576,1024)),rows.count((576,560)))
        self.assertEqual(rows,fixture_plan(hist))
    def test_config_only_trials_differ(self):
        base=dict(model="z-image-turbo",training_loop=dict(batch_size=1,num_epochs=10,timestep_type="sigmoid"),optimizer={"name":"AdamW"},gradient_checkpointing=True)
        d=config_for(base,Path("/tmp/isolate/run"),32)
        self.assertEqual(d["training_loop"],dict(batch_size=32,num_epochs=2,timestep_type="sigmoid"))
        self.assertEqual(d["optimizer"],base["optimizer"])
        self.assertEqual(base["training_loop"]["batch_size"],1)
        self.assertEqual(d["data"],"/tmp/isolate/dataset")
        self.assertEqual([b for m,b in RUNS if m=="optimized"],[1,2,4,8,16,32])
    def test_actual_native_updates_exclude_warmup(self):
        rows=[];step=0;counter=iter(range(100))
        x=Window(It(),lambda:step,3,rows,clock=lambda:next(counter))
        for batch in x:step+=1
        r=result_row(rows,1)
        self.assertEqual((r["timedImages"],r["timedUpdates"],r["allUpdates"],r["secPerImage"]),(4,2,3,.5))
        rows[1]["delta"]=0
        with self.assertRaises(ValueError):result_row(rows,1)
    def test_promising_same_process_extension(self):
        rows=[];step=0;counter=iter(range(100))
        for batch in Window(It(),lambda:step,3,rows,clock=lambda:next(counter),extend=lambda rows:len(rows)==3):step+=1
        self.assertEqual(step,6)
        self.assertEqual(result_row(rows,1)["timedUpdates"],5)
    def test_caption_fixture_uses_metadata_quantiles(self):
        out=caption_lengths({"3":5,"73":90,"309":5},100)
        self.assertEqual((out.count(3),out.count(73),out.count(309)),(5,90,5))
    def test_only_verified_compatible_architecture_can_be_rented(self):
        from unittest.mock import patch
        from coordinator import Client, DedicatedClient
        rows=[{"cpu_arch":"amd64","verification":"verified"},{"cpu_arch":"aarch64","verification":"verified"},{"cpu_arch":"amd64","verification":"unverified"}]
        client=object.__new__(DedicatedClient)
        with patch.object(Client,"profile_quotes",return_value=rows):
            self.assertEqual(client.profile_quotes(45,{}),rows[:1])
if __name__=="__main__":unittest.main()
