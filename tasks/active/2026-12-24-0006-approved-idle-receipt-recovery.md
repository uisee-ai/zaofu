# Recover idle reporting after a durable Controller disposition
> 状态: active

- Reproduce a closed observation gap with a later accepted record -> verify: check the Controller can report a processed prefix beyond the accepted prefix.
- Reconcile without converting rejected records into successful ACKs -> verify: check the pending count clears, the original disposition remains distinct, and snapshot rollback replays retained ACKs with unchanged IDs.
