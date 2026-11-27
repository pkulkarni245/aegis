# Policy Transitions, Epochs & Dual-Mode Migration

Modifying quasi-identifier generalization rules on a live anonymized dataset carries a well-known mixed-granularity re-identification risk. Aegis v0.3.0 formalizes policy transitions through a deterministic classifier (`check_policy_transition`) and two safe migration protocols (`migrate_policy`).

## 1. Transition Classification

Given active policy $P$ and candidate policy $P'$, `aegis._core.check_policy_transition` inspects each QI pair:

- **`IDENTICAL`**: Generalizer specification matches identically.
- **`PURE_COARSENING`**: $g_{\text{new}} \circ g_{\text{old}} = g_{\text{new}}$ holds for all QIs without altering boundaries:
  - Integer/float `bin_width` increases by an integer multiple with aligned origin ($w' = m \cdot w$).
  - Explicit `edges` strictly subset existing cutpoints ($E' \subseteq E$).
  - String `prefix` length shrinks ($L' \le L$).
  - Temporal `truncate` coarsens along `second -> minute -> hour -> day -> week -> month -> quarter -> year`.
  - Categoric `value_map` merges buckets monotonically.
- **`BOUNDARY_SHIFT`**: Any non-composable change (e.g., `[0, 10, 20, ..., 80, 90, 100]` switching to `[0, 65, 85, 95, 110]`), adding/removing QIs, or changing subject models.

```bash
aegis policy check-transition --old policy_v1.json --new policy_v2.json --json
```

## 2. Dual-Mode Execution Paths

### Mode 1: `PURE_COARSENING` In-Place Atomic Rewrite
1. Pause background reconciler/snapshotter/hydrator threads cleanly.
2. Stream protected table batches through `transform_batch_qis(new_policy, batch)` and atomically replace protected storage (`DuckDB` `CREATE OR REPLACE TABLE` inside transaction; `Delta Lake` copy-on-write overwrite).
3. Swap `Engine`, rebuild Stage 2 trie from transformed storage, and update `active_policy_metadata`.
4. Re-evaluate quarantined rows against combined historical + quarantined counts (enabling instant $T=0$ release when merging with existing cohorts), shredding `_aegis_raw_vault` on released rows.

### Mode 2: `BOUNDARY_SHIFT` Epoch Cutover (`_aegis_policy_epoch`)
Because previously admitted rows cannot be re-binned across shifted boundaries without access to raw values:
1. Freeze all existing admitted rows untouched at epoch $e$ (`_aegis_policy_epoch = e`), where every equivalence class already satisfies $c \ge k$.
2. Increment `_aegis_policy_epoch` to $e + 1$ and initialize a clean Stage 2 trie for the new epoch.
3. Decrypt open `_aegis_raw_vault` rows in memory using the active `vault_keyring`, re-evaluate under $P'$ into epoch $e + 1$, admit newly compliant cohorts (shredding their vaults), and preserve `_aegis_quarantined_at` on remaining rows.
4. For `subject_model: ENTITY`, automatically apply epoch-scoped token re-keying (`tok_e{epoch}_{hmac[:24]}`) unless `allow_cross_epoch_entity_link` is explicitly requested, mitigating longitudinal intersection attacks across incompatible lattices.

## 3. Multi-Replica CAS Coordination (`StalePolicyEpochError`)

`DuckDBAdapter` and `DeltaAdapter` persist `(active_policy_hash, active_policy_epoch)` in storage metadata (`versions` table / Delta commit custom metadata) and `state_dir/active_policy.json`. Any concurrent replica committing under an outdated `policy_hash` deterministically receives `StalePolicyEpochError`, reloads the active policy + snapshot under `_commit_lock`, re-evaluates its in-flight batch, and retries transparently.
