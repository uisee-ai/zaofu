# Recover idle reporting after a durable Controller disposition
> 状态: done
> 实现 commit: 45d8b206 fix: reconcile processed receipts across closed observation gaps

- Reproduce a closed observation gap with a later accepted record -> verify: check the Controller can report a processed prefix beyond the accepted prefix.
- Reconcile without converting rejected records into successful ACKs -> verify: check the pending count clears, the original disposition remains distinct, and snapshot rollback replays retained ACKs with unchanged IDs.

## Verification

- The regression reproduced the invalid watermark failure before the fix. With the fix, the managed, idle activity, workspace and observation tests passed (94 tests).
- The deterministic plan from `python scripts/dev-verify.py run --base HEAD --tests tests/test_controller_managed.py` passed all 209 tests across 15 files. This excludes host and real provider tiers.
- On the shared K3s cluster, the owner stopped GM10, the administrator changed only its image, and the owner started it on the same PVC. The heartbeat changed from partial with two pending records to success with zero pending records. The previous operation and turn remain rejected with audited close dispositions. No provider request was needed.
