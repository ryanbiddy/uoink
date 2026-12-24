# Review a Uoink change

Review the combined diff at the commit you intend to merge, including
changed assertions. Trace the user's action to the saved item. Ask for
[verification evidence](verify.md) from that revision. If an agent wrote
the change, use a different model family for independent review.

## What blocks approval

- A 30-minute talk has 39 seconds of captions and Uoink calls it complete.
  Check the source words and timestamps through the last spoken passage.
- Search opens the wrong same-title item, or an export swaps one source for
  another. Compare IDs, original links and passages, even when totals match.
- An interrupted save loses a shelf, duplicates the item, overwrites a note
  or discards saved post text after a video failure. Check what survives
  restart and what the [CLI reports](docs/cli.md).
- After a retry, both paired computers switch from 180 cues to four. They
  agree, but both now search the wrong copy. Compare selected content and
  search hits on each computer before and after sync.

## Evidence before merge

Use the highest applicable tier. For all tiers, resolve blocking findings
and require green stdlib tests on Ubuntu and Windows plus CodeQL on the
reviewed commit. Merge by hand. Keep a change open if a required result
is missing.

| Change | What the reviewer checks |
| --- | --- |
| Docs only | Confirm the diff changes only documentation and pointers. Follow the links, replay the commands in isolation and check each claim against output. Label blocked examples. |
| Dependency bump | Inspect the lockfile and transitive changes. Install cleanly on affected platforms, run the affected suites and exercise the consumer, including its build or import. Use the code tier for behavior changes. |
| Code | Run the applicable [CI suites](.github/workflows/ci.yml) and the changed user flow. For a fix, reproduce on base, repeat on the candidate and keep a regression test. Check failure and recovery as well as success. |
| Release | Meet the code bar. Test the actual packages on each target, both fresh and over a populated disposable library. Verify versions, contents and saved data after restart. Restore an older index on one of two paired test computers and confirm sync preserves the newer note and correct transcript on both. |

A merge doesn't authorize a release. Record failed attempts, untested
platforms and any behavior you couldn't reproduce. Keep private logs out
of the PR.

## Three rounds maximum

One round is an independent review of one revision. Group findings by
revision and include the failing input, expected result and actual output.
Recheck the original failure after each revision. If the same cause
survives two fixes, revisit the design early.

After a third failed round, **stop patching and leave the change unmerged**.
The author writes a root-cause assessment and a design explaining why the
fixes failed, what saved data must survive and which test would disprove
the new design. Reaching the cap never grants permission to ship.
