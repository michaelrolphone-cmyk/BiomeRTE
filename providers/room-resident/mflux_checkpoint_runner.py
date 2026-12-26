"""Owner-owned native checkpoint synchronization, without class monkeypatches."""
import argparse,json,os,time
from pathlib import Path

def receipt_state_class(native_state,root):
    """Subclass native state only to publish successful save receipts."""
    root=Path(root)
    class ReceiptState(native_state):
        last_saved=None
        def should_save(self,training_spec):
            telemetry=getattr(self,"room_telemetry",None)
            if telemetry is not None:telemetry.update(self.iterator.num_iterations)
            return super().should_save(training_spec)
        def save(self,adapter,training_spec):
            step=self.iterator.num_iterations
            file=Path(training_spec.checkpoint.output_path)/"checkpoints"/f"{step:07d}_checkpoint.zip"
            if step==self.last_saved and file.is_file():return
            started=time.monotonic()
            try:super().save(adapter,training_spec)
            except BaseException as error:
                # Native saver owns its temporary member files. A failed save
                # is never reported as a checkpoint; keep only truthful facts.
                from mflux_training_runtime import atomic_json
                atomic_json(root/"checkpoint-failure.json",dict(step=step,errorType=type(error).__name__,error=str(error),zipExists=file.is_file()))
                raise
            telemetry=getattr(self,"room_telemetry",None)
            if telemetry is not None:telemetry.checkpoint(time.monotonic()-started)
            if not file.is_file():raise RuntimeError("Native checkpoint not saved")
            self.last_saved=step
            with (root/"receipts.jsonl").open("a") as f:
                f.write(json.dumps(dict(step=step,file=str(file)))+"\n");f.flush();os.fsync(f.fileno())
            if (root/"yield").exists():raise SystemExit(75)
    return ReceiptState

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--root",required=True);p.add_argument("--config");p.add_argument("--resume");p.add_argument("--adapter");p.add_argument("--cache-root");p.add_argument("--runtime-policy")
    a=p.parse_args();root=Path(a.root)
    from mflux_cuda_runtime import configure
    configure(a.config,a.resume,root,a.runtime_policy)
    from mflux.models.common.training.state.training_state import TrainingState
    from mflux_warm_start import run_training
    run_training(config=a.config,resume=a.resume,parent_adapter=a.adapter,root=root,cache_root=a.cache_root,
                 policy_path=a.runtime_policy,state_type=receipt_state_class(TrainingState,root))
if __name__=="__main__":main()
