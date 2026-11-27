"""Policy transition checking, dual-mode migration, epoch entity re-keying, and aggregates."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional, Sequence

import pyarrow as pa

from aegis import _core
from aegis.adapters.base import QuarantineFilter
from aegis.exceptions import ConfigurationError
from aegis.policy import Policy
from aegis.reconciler import unpack_quarantined_table

if TYPE_CHECKING:
    from aegis.gate import AegisGate


def derive_epoch_pseudonym(audit_key: bytes, token: str, epoch: int) -> str:
    """Derive deterministic epoch-scoped entity pseudonym preventing cross-epoch linkage (T-1)."""
    mac = hmac.new(
        audit_key,
        f"epoch:{int(epoch)}:{token}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"tok_e{int(epoch)}_{mac[:24]}"


def rekey_entity_column(
    data: pa.RecordBatch | pa.Table,
    entity_col: str,
    audit_key: bytes,
    epoch: int,
) -> pa.RecordBatch | pa.Table:
    """Apply epoch-scoped pseudonymization to `entity_col` when epoch > 1."""
    if not entity_col or entity_col not in data.schema.names or int(epoch) <= 1:
        return data

    vals = data[entity_col].to_pylist()
    rekeyed = [
        None if v is None else derive_epoch_pseudonym(audit_key, str(v), int(epoch)) for v in vals
    ]
    new_arr = pa.array(rekeyed, type=pa.string())
    idx = data.schema.get_field_index(entity_col)
    if isinstance(data, pa.RecordBatch):
        arrays = [data.column(i) if i != idx else new_arr for i in range(data.num_columns)]
        fields = [
            data.schema.field(i)
            if i != idx
            else pa.field(entity_col, pa.string(), data.schema.field(i).nullable)
            for i in range(data.num_columns)
        ]
        return pa.RecordBatch.from_arrays(arrays, schema=pa.schema(fields))
    return data.set_column(idx, entity_col, new_arr)


def preserve_quarantine_timestamps(
    plan_quarantined: pa.RecordBatch,
    orig_q_slice: pa.Table,
    *,
    keep_original_identity: bool,
) -> pa.RecordBatch:
    """Merge original `_aegis_quarantined_at` (and optionally identity) into re-evaluated rows."""
    names = list(plan_quarantined.schema.names)
    fields = list(plan_quarantined.schema)
    arrays = [plan_quarantined.column(i) for i in range(plan_quarantined.num_columns)]

    if "_aegis_quarantined_at" in orig_q_slice.column_names and "_aegis_quarantined_at" in names:
        q_idx = names.index("_aegis_quarantined_at")
        arrays[q_idx] = orig_q_slice["_aegis_quarantined_at"].combine_chunks()
        fields[q_idx] = orig_q_slice.schema.field("_aegis_quarantined_at")

    if "_aegis_batch_id" in orig_q_slice.column_names and "_aegis_batch_id" in names:
        b_idx = names.index("_aegis_batch_id")
        arrays[b_idx] = orig_q_slice["_aegis_batch_id"].combine_chunks()
        fields[b_idx] = orig_q_slice.schema.field("_aegis_batch_id")

    if keep_original_identity:
        if "_aegis_row_id" in orig_q_slice.column_names and "_aegis_row_id" in names:
            r_idx = names.index("_aegis_row_id")
            arrays[r_idx] = orig_q_slice["_aegis_row_id"].combine_chunks()
            fields[r_idx] = orig_q_slice.schema.field("_aegis_row_id")
        if "_aegis_raw_vault" in orig_q_slice.column_names and "_aegis_raw_vault" in names:
            orig_vault = orig_q_slice["_aegis_raw_vault"].to_pylist()
            if any(v is not None for v in orig_vault):
                v_idx = names.index("_aegis_raw_vault")
                arrays[v_idx] = orig_q_slice["_aegis_raw_vault"].combine_chunks()
                fields[v_idx] = orig_q_slice.schema.field("_aegis_raw_vault")

    return pa.RecordBatch.from_arrays(arrays, schema=pa.schema(fields))


def write_active_policy_state(state_dir: Path, table_name: str, policy: Policy) -> Path:
    """Persist active policy JSON in `state_dir/active_policy.json` (mode 0600) for replica sync."""
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = state_dir / "active_policy.json"
    tmp = state_dir / f".active_policy.{table_name}.tmp"
    payload = json.dumps(policy.raw, indent=2)
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with open(fd, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(str(tmp), str(target))
    return target


def migrate_policy(
    gate: AegisGate,
    new_policy: Policy,
    *,
    keyring: Optional[dict[str, bytes]] = None,
    revoked_windows: Optional[Sequence[int]] = None,
    allow_cross_epoch_entity_link: bool = False,
) -> dict[str, Any]:
    """Execute dual-mode migration (PURE_COARSENING rewrite or BOUNDARY_SHIFT epoch cutover)."""
    if not gate.is_open or gate.engine is None:
        raise RuntimeError("AegisGate must be opened before migrating policy")

    old_policy = gate.policy
    old_hash = gate.engine.policy_hash()
    old_epoch = int(old_policy.raw.get("epoch", 1))
    transition = _core.check_policy_transition(old_policy.json_str, new_policy.json_str)
    kind = str(transition["transition"])

    # Determine target epoch & materialize final policy JSON
    raw_new = json.loads(new_policy.json_str)
    if kind == "BOUNDARY_SHIFT":
        new_epoch = max(old_epoch + 1, int(raw_new.get("epoch", old_epoch + 1)))
    else:
        new_epoch = old_epoch
    raw_new["epoch"] = new_epoch
    final_policy = Policy.load(raw_new)

    vault_enabled = bool(final_policy.raw.get("quarantine", {}).get("encrypted_raw_vault", False))
    eff_keyring = dict(keyring) if keyring is not None else {}
    if gate._resolved_vault_key is not None and gate._resolved_vault_key_id not in eff_keyring:
        eff_keyring[gate._resolved_vault_key_id] = gate._resolved_vault_key

    if kind == "BOUNDARY_SHIFT" and vault_enabled and not eff_keyring:
        # Only fail if there are actually vaulted rows waiting in quarantine
        q_check = gate.adapter.read_quarantined(QuarantineFilter(state="QUARANTINED", reason=None))
        if (
            q_check.num_rows > 0
            and "_aegis_raw_vault" in q_check.column_names
            and any(v is not None for v in q_check["_aegis_raw_vault"].to_pylist())
        ):
            raise ConfigurationError(
                "Vault keyring required for BOUNDARY_SHIFT migration over encrypted_raw_vault rows"
            )

    # Pause background threads cleanly outside _commit_lock to prevent deadlocks
    gate._pause_background_threads()
    migrated_rows = 0
    admitted_from_quarantine = 0
    remaining_quarantined = 0
    new_watermark = gate.engine.watermark()
    event_type = "EPOCH_CUTOVER" if kind == "BOUNDARY_SHIFT" else "POLICY_MIGRATION"

    try:
        with gate._commit_lock:
            old_engine = gate.engine
            assert old_engine is not None
            migration_batch_id = (
                f"migrate-{kind.lower()}-e{new_epoch}-{final_policy.policy_hash[:12]}"
            )
            # Pre-read and decrypt vault rows using old_engine so AAD binds old schema_signature
            q_tbl = gate.adapter.read_quarantined(
                QuarantineFilter(state="QUARANTINED", reason=None)
            )
            pre_decrypted_eval_tbl: Optional[pa.Table] = None
            pre_decrypted_used = False
            if (
                q_tbl.num_rows > 0
                and eff_keyring
                and "_aegis_raw_vault" in q_tbl.column_names
                and any(v is not None for v in q_tbl["_aegis_raw_vault"].to_pylist())
            ):
                q_full_batch = q_tbl.combine_chunks().to_batches()[0]
                rev_list = list(revoked_windows) if revoked_windows is not None else None
                dec_batch = old_engine.decrypt_quarantine_vault(q_full_batch, eff_keyring, rev_list)
                pre_decrypted_eval_tbl = pa.Table.from_batches([dec_batch])
                pre_decrypted_used = True

            if kind in ("IDENTICAL", "PURE_COARSENING"):
                # 1. Atomically transform protected table under g_new
                prot_schema = gate.adapter.describe_schema()
                all_cols = list(prot_schema.names)
                if all_cols:
                    _wm, reader = gate.adapter.open_snapshot(all_cols)
                    transformed_batches = []
                    for batch in reader:
                        if batch.num_rows == 0:
                            continue
                        t_batch = _core.transform_batch_qis(final_policy.json_str, batch)
                        transformed_batches.append(t_batch)
                        migrated_rows += t_batch.num_rows

                    if transformed_batches:
                        new_table = pa.Table.from_batches(transformed_batches)
                    else:
                        new_table = pa.Table.from_batches([], schema=prot_schema)
                    new_watermark = gate.adapter.replace_protected_table(
                        new_table, final_policy.policy_hash, new_epoch, migration_batch_id
                    )
                else:
                    gate.adapter.set_active_policy_metadata(final_policy.policy_hash, new_epoch)
                    new_watermark = gate.adapter.current_watermark()

                # 2. Swap Engine and rebuild trie from transformed table
                gate._swap_engine_unlocked(final_policy)
                write_active_policy_state(gate.state_dir, final_policy.table_name, final_policy)
                cols = gate._all_policy_columns()
                snap_wm, snap_reader = gate.adapter.open_snapshot(cols)
                assert gate.engine is not None
                gate.engine.build_begin(snap_wm)
                for b in snap_reader:
                    if b.num_rows > 0:
                        gate.engine.build_feed(b)
                gate.engine.build_finish()
                gate._load_stage1_bounds()

            else:
                # BOUNDARY_SHIFT: keep historical epoch untouched; fresh trie for new_epoch
                gate.adapter.set_active_policy_metadata(final_policy.policy_hash, new_epoch)
                gate._swap_engine_unlocked(final_policy)
                write_active_policy_state(gate.state_dir, final_policy.table_name, final_policy)
                assert gate.engine is not None
                new_watermark = gate.adapter.current_watermark()
                gate.engine.build_begin(new_watermark)
                gate.engine.build_finish()
                gate._load_stage1_bounds()

            # 3. Re-evaluate open quarantine rows under final_policy
            if q_tbl.num_rows > 0:
                schema = gate.adapter.describe_schema()
                decrypted_vault_used = pre_decrypted_used
                if pre_decrypted_eval_tbl is not None:
                    clean_batch, row_ids = unpack_quarantined_table(
                        pre_decrypted_eval_tbl, schema, keep_audit=False
                    )
                else:
                    clean_batch, row_ids = unpack_quarantined_table(q_tbl, schema, keep_audit=False)

                if (
                    kind == "BOUNDARY_SHIFT"
                    and final_policy.subject_model == "ENTITY"
                    and final_policy.entity_key
                    and not allow_cross_epoch_entity_link
                    and gate._resolved_audit_key is not None
                ):
                    rekeyed = rekey_entity_column(
                        clean_batch,
                        final_policy.entity_key,
                        gate._resolved_audit_key,
                        new_epoch,
                    )
                    assert isinstance(rekeyed, pa.RecordBatch)
                    clean_batch = rekeyed

                if clean_batch.num_rows > 0:
                    caps = gate.adapter.capabilities()
                    eval_batch = clean_batch
                    if "_aegis_policy_epoch" in eval_batch.schema.names:
                        ep_idx = eval_batch.schema.get_field_index("_aegis_policy_epoch")
                        ep_arr = pa.array([int(new_epoch)] * eval_batch.num_rows, type=pa.int64())
                        eval_batch = pa.RecordBatch.from_arrays(
                            [
                                eval_batch.column(i) if i != ep_idx else ep_arr
                                for i in range(eval_batch.num_columns)
                            ],
                            schema=eval_batch.schema,
                        )
                    plan = gate.engine.evaluate(
                        eval_batch,
                        f"{migration_batch_id}-q",
                        batch_id_column=caps.batch_id_column,
                        path="auto",
                        release=False,
                    )
                    verdicts = [str(v) for v in plan.row_verdicts.to_pylist()]
                    admitted_orig_ids = [
                        row_ids[i] for i, v in enumerate(verdicts) if v == "ADMITTED"
                    ]
                    stay_indices = [i for i, v in enumerate(verdicts) if v != "ADMITTED"]
                    admitted_from_quarantine = len(admitted_orig_ids)
                    remaining_quarantined = len(stay_indices)

                    if plan.admitted is not None and plan.admitted.num_rows > 0:
                        adm_batch = plan.admitted
                        if "_aegis_policy_epoch" not in adm_batch.schema.names:
                            adm_batch = adm_batch.append_column(
                                pa.field("_aegis_policy_epoch", pa.int64(), nullable=True),
                                pa.array([int(new_epoch)] * adm_batch.num_rows, type=pa.int64()),
                            )
                        commit_res = gate.adapter.commit(
                            adm_batch,
                            None,
                            f"{migration_batch_id}-qadm",
                            expected_watermark=gate.engine.watermark(),
                            metadata={
                                "policy_hash": final_policy.policy_hash,
                                "policy_epoch": str(new_epoch),
                                "migration": "true",
                            },
                            released_row_ids=admitted_orig_ids or None,
                        )
                        if not commit_res.already_committed:
                            # Create an apply-safe plan or call apply directly
                            gate.engine.apply(plan, commit_res.new_watermark)
                            new_watermark = commit_res.new_watermark
                    elif plan.quarantined is not None and plan.quarantined.num_rows > 0:
                        # Update trie/quarantine index even if 0 rows admitted
                        gate.engine.apply(plan, gate.engine.watermark())

                    if (
                        plan.quarantined is not None
                        and plan.quarantined.num_rows > 0
                        and stay_indices
                    ):
                        orig_stay_slice = q_tbl.take(stay_indices)
                        if decrypted_vault_used:
                            # Keep new _aegis_row_id paired with newly encrypted _aegis_raw_vault,
                            # preserve original _aegis_quarantined_at, and delete old row entries.
                            upd_stay = preserve_quarantine_timestamps(
                                plan.quarantined, orig_stay_slice, keep_original_identity=False
                            )
                            stay_old_ids = [row_ids[i] for i in stay_indices]
                            gate.adapter.delete_quarantined(
                                stay_old_ids, batch_id=f"{migration_batch_id}-qrot"
                            )
                            gate.adapter.commit(
                                None,
                                upd_stay,
                                f"{migration_batch_id}-qins",
                                expected_watermark=gate.adapter.current_watermark(),
                                metadata={
                                    "policy_hash": final_policy.policy_hash,
                                    "policy_epoch": str(new_epoch),
                                    "migration": "true",
                                },
                            )
                        else:
                            upd_stay = preserve_quarantine_timestamps(
                                plan.quarantined, orig_stay_slice, keep_original_identity=True
                            )
                            gate.adapter.update_quarantine_rows(
                                upd_stay, final_policy.policy_hash, f"{migration_batch_id}-qupd"
                            )

            # 4. Persist snapshot and audit ledger
            snap_dir = gate.state_dir / "snapshots"
            snap_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            snap_path = snap_dir / f"{final_policy.table_name}.aegissnap"
            try:
                gate.engine.write_snapshot(str(snap_path))
            except Exception:
                pass

            if gate._ledger is not None:
                gate._ledger.append_entry(
                    event_type=event_type,
                    batch_id=migration_batch_id,
                    policy_hash=final_policy.policy_hash,
                    watermark_before=str(old_epoch),
                    watermark_after=str(new_watermark),
                    counts={
                        "migrated_protected_rows": migrated_rows,
                        "released_from_quarantine": admitted_from_quarantine,
                        "remaining_quarantined": remaining_quarantined,
                    },
                    reasons={},
                    details={
                        "transition": kind,
                        "from_policy_hash": old_hash,
                        "to_policy_hash": final_policy.policy_hash,
                        "from_epoch": old_epoch,
                        "to_epoch": new_epoch,
                    },
                )
    finally:
        gate._resume_background_threads()

    return {
        "transition": kind,
        "from_policy_hash": old_hash,
        "to_policy_hash": final_policy.policy_hash,
        "from_epoch": old_epoch,
        "to_epoch": new_epoch,
        "migrated_protected_rows": migrated_rows,
        "released_from_quarantine": admitted_from_quarantine,
        "remaining_quarantined": remaining_quarantined,
        "watermark": new_watermark,
        "entity_rekeyed": bool(
            kind == "BOUNDARY_SHIFT"
            and final_policy.subject_model == "ENTITY"
            and not allow_cross_epoch_entity_link
        ),
    }


def inspect_aggregates(gate: AegisGate) -> dict[str, Any]:
    """Return strictly k-suppressed operational quarantine and trie aggregates (K-G6)."""
    if not gate.is_open or gate.engine is None:
        raise RuntimeError("AegisGate must be opened before inspecting aggregates")

    k = gate.policy.k
    snap_classes = gate.engine.export_trie_snapshot_classes()
    total_admitted = sum(int(c.get("count", 0)) for c in snap_classes)

    q_tbl = gate.adapter.read_quarantined(QuarantineFilter(state="QUARANTINED", reason=None))
    total_q = q_tbl.num_rows

    now = datetime.datetime.now(datetime.timezone.utc)
    dwell_hist = {
        "<1h": 0,
        "1h_24h": 0,
        "1d_7d": 0,
        "7d_14d": 0,
        "gt_14d": 0,
    }
    oldest_age_sec = 0.0
    by_reason: dict[str, int] = {}
    by_policy_hash: dict[str, int] = {}
    q_class_counts: dict[str, int] = {}

    if total_q > 0:
        if "_aegis_reason" in q_tbl.column_names:
            for r in q_tbl["_aegis_reason"].to_pylist():
                key = str(r or "UNKNOWN")
                by_reason[key] = by_reason.get(key, 0) + 1
        if "_aegis_policy_hash" in q_tbl.column_names:
            for ph in q_tbl["_aegis_policy_hash"].to_pylist():
                key = str(ph or "unknown")
                by_policy_hash[key] = by_policy_hash.get(key, 0) + 1
        if "_aegis_class_id" in q_tbl.column_names:
            for cid in q_tbl["_aegis_class_id"].to_pylist():
                if cid is not None:
                    scid = str(cid)
                    q_class_counts[scid] = q_class_counts.get(scid, 0) + 1
        if "_aegis_quarantined_at" in q_tbl.column_names:
            for raw_ts in q_tbl["_aegis_quarantined_at"].to_pylist():
                if raw_ts is None:
                    continue
                if isinstance(raw_ts, datetime.datetime):
                    ts_utc = (
                        raw_ts.replace(tzinfo=datetime.timezone.utc)
                        if raw_ts.tzinfo is None
                        else raw_ts.astimezone(datetime.timezone.utc)
                    )
                else:
                    try:
                        ts_utc = datetime.datetime.fromisoformat(
                            str(raw_ts).replace("Z", "+00:00").replace(" ", "T")
                        )
                        if ts_utc.tzinfo is None:
                            ts_utc = ts_utc.replace(tzinfo=datetime.timezone.utc)
                    except Exception:
                        continue
                age_sec = max(0.0, (now - ts_utc).total_seconds())
                if age_sec > oldest_age_sec:
                    oldest_age_sec = age_sec
                if age_sec < 3600:
                    dwell_hist["<1h"] += 1
                elif age_sec < 86400:
                    dwell_hist["1h_24h"] += 1
                elif age_sec < 7 * 86400:
                    dwell_hist["1d_7d"] += 1
                elif age_sec < 14 * 86400:
                    dwell_hist["7d_14d"] += 1
                else:
                    dwell_hist["gt_14d"] += 1

    # Compute near-k deficit histogram without ever exposing QI literals or class IDs
    trie_by_cid = {str(c["class_id"]): int(c.get("count", 0)) for c in snap_classes}
    deficit_hist: dict[str, int] = {f"deficit_{d}": 0 for d in range(1, max(1, k))}
    for cid, q_cnt in q_class_counts.items():
        combined = trie_by_cid.get(cid, 0) + q_cnt
        deficit = max(1, k - combined)
        if deficit < k:
            bucket = f"deficit_{deficit}"
            deficit_hist[bucket] = deficit_hist.get(bucket, 0) + 1

    return {
        "table": gate.policy.table_name,
        "policy_hash": gate.engine.policy_hash(),
        "policy_epoch": int(gate.policy.raw.get("epoch", 1)),
        "k": k,
        "total_admitted_rows": total_admitted,
        "total_quarantined_open": total_q,
        "oldest_quarantine_age_seconds": round(oldest_age_sec, 3),
        "dwell_histogram": dwell_hist,
        "by_reason": by_reason,
        "by_policy_hash": by_policy_hash,
        "near_k_deficit_histogram": deficit_hist,
        "k_suppressed": True,
    }
