# Merging

The next bot lands a change. Its workflow is `reusable-next-bot.yml`; copy `examples/next-bot/next-bot-caller.yml`.
The `next bot` puts `next:reverted` on a reverted change, opens an issue `next is red` with `next-red`, and writes `Next-group:`
into the commit. Its markers are `next-report:` and `next-revert-failed`, its branches `next-bot/queue-waiting`.
The `wake-next` job wakes it; `next:unblock` is the repair label and `botvaerk_next` the package.

```sh
python3 -m botvaerk_next
```
