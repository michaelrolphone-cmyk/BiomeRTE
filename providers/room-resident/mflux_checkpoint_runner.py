"""Use MFLUX native checkpoints as synchronization receipts on either accelerator."""
import argparse,json,os,sys
from pathlib import Path
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",required=True);p.add_argument("--config");p.add_argument("--resume");p.add_argument("--adapter")
    a=p.parse_args();root=Path(a.root);yield_file=root/"yield";receipts=root/"receipts.jsonl"
    from mflux_cuda_runtime import configure
    configure(a.config,a.resume,root)
    from mflux.models.common.training.state.training_state import TrainingState
    original=TrainingState.save;last_saved=None
    def save(state,adapter,spec):
        nonlocal last_saved
        step=state.iterator.num_iterations;file=Path(spec.checkpoint.output_path)/"checkpoints"/f"{step:07d}_checkpoint.zip"
        if step==last_saved and file.is_file():return
        original(state,adapter,spec);last_saved=step
        if not file.is_file():raise RuntimeError("Native checkpoint not saved")
        with receipts.open("a") as f:
            f.write(json.dumps(dict(step=step,file=str(file)))+"\n");f.flush();os.fsync(f.fileno())
        if yield_file.exists():raise SystemExit(75)
    TrainingState.save=save
    if a.adapter and not a.resume:
        import mflux_warm_start
        sys.argv=[sys.argv[0],"--config",a.config,"--adapter",a.adapter];mflux_warm_start.main()
    else:
        from mflux.models.common.cli.train import main as native
        sys.argv=[sys.argv[0]]+(["--resume",a.resume] if a.resume else ["--config",a.config]);result=native()
        if result:raise SystemExit(result)
if __name__=="__main__":main()
