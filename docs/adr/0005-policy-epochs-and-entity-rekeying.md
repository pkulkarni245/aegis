# ADR-0005: Dual-Mode Policy Epochs & Cross-Epoch Entity Re-Keying

- **Status:** Accepted (Aegis v0.3.0)
- **Context:** Upgrading a live $k$-anonymity policy causes mixed-granularity leakage if rows evaluated under mutually overlapping lattices sit in the same equiv-class namespace or remain joinable per `ENTITY` across epochs (`m`-invariance intersection attack).
- **Decision:** Classify every policy transition via `check_policy_transition`:
  1. **`PURE_COARSENING`:** Rewrites historical rows atomically into $g_{\text{new}}$ when $g_{\text{new}} \circ g_{\text{old}} = g_{\text{new}}$, preserving a single unified Stage 2 trie and releasing quarantined rows immediately when merged cohorts reach $k$.
  2. **`BOUNDARY_SHIFT`:** Keeps historical rows frozen in their verified epoch $e$, advances `_aegis_policy_epoch` to $e + 1$ with a clean Stage 2 trie, re-evaluates vaulted quarantine rows into $e + 1$, and automatically applies epoch-scoped HMAC pseudonymization to `ENTITY` identifiers unless `allow_cross_epoch_entity_link` is set.
  3. Storage metadata `(policy_hash, policy_epoch)` enforces CAS replica fences (`StalePolicyEpochError`).
- **Consequences:** Eliminates cross-epoch intersection attacks and stale-replica split-brain without mutating or re-exposing frozen historical partitions.
