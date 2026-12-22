# Sealed 2026 R12-23 one-shot diagnostic: custody design v1 (design only, execution HOLD)

Status: DESIGN FOR REVIEW. Execution stays HOLD until Codex has reviewed this
design and Matt gives explicit written approval (DR-2026-12-17-011 as
amended). The block is post-selection contaminated (the rev 4 stability check
saw its outcomes), so any result is labelled
`SEALED_DIAGNOSTIC_POST_SELECTION_CONTAMINATED` and is never an independent test.

## Why the earlier path failed
Codex C1-R2 (2026-12-17) showed the token plus local freeze/receipt could be
bypassed: an empty binding passed, and a receipt lived in one clone, so another
workspace could run again. The design below closes both.

## Requirements
1. **Exact approval binding.** An approval file lists the SHA-256 of every
   input (sealed results/qualifying split files, practice view, schedule
   inputs), the code tree hash, both frozen model configs and the seed rule.
   An empty or partial list is refused.
2. **Atomic single-use claim that holds across workspaces.** A local
   `O_EXCL` file (the prototype) is atomic only on one filesystem. The real
   claim must use a shared primitive that fails if it already exists, for
   example creating a git ref `refs/sealed-claims/<claim_id>` through the
   GitHub API (a second create returns 422), protected so it cannot be
   deleted or moved. The claim body binds the approval hash.
3. **Fail closed.** Any hash mismatch, missing input, exception or partial
   output marks the claim USED_FAILED; there is no retry and no second claim
   for the same approval. A new run needs a new approval from Matt.
4. **Immutable outputs.** Outputs are written once, hashed into the claim
   record, and copied to the Drive archive with read-back before anyone looks
   at them.
5. **No adaptive reruns.** Model code and configs are frozen before the
   claim; nothing learned from the output can feed back into 2026 or 2027
   development without a new, separately approved protocol.
6. **Audit trail.** Claim ref, approval, input hashes, output hashes and
   archive read-back are recorded in the manifest.

## Prototype in this PR
`firewall_v1.OneShotClaim` implements 1, 3 (single claim), 4 (0444 outputs
written once) on **synthetic inputs only**; it refuses any real sealed 2026
target and any approval not marked synthetic. It does not implement the
cross-workspace claim (2), which needs repository settings and Matt's approval.
