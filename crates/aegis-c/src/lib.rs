//! Aegis C ABI crate implementing Mode M4 (AEG-ADP-040).
//!
//! Provides a stable C API for in-database callouts (e.g. Oracle PL/SQL `extproc`, MLE)
//! and external foreign-function interface consumers.

use std::ffi::{CStr, CString};
use std::os::raw::c_char;
use std::path::Path;
use std::sync::Arc;

use aegis_core::engine::EngineCore;
use aegis_core::gate::{EvalOptions, ExecutionPath};
use aegis_core::policy::Policy;
use arrow_array::{ArrayRef, RecordBatch, StringArray};
use arrow_schema::{DataType, Field, Schema};

/// Opaque wrapper struct holding the Aegis engine instance.
pub struct AegisEngineHandle {
    pub core: EngineCore,
}

fn set_error(err_buf: *mut c_char, err_len: usize, msg: &str) {
    if !err_buf.is_null() && err_len > 0 {
        let cs = CString::new(msg).unwrap_or_default();
        let bytes = cs.as_bytes_with_nul();
        let copy_len = bytes.len().min(err_len);
        unsafe {
            std::ptr::copy_nonoverlapping(bytes.as_ptr() as *const c_char, err_buf, copy_len);
            *err_buf.add(copy_len - 1) = 0;
        }
    }
}

/// Returns the Aegis library semantic version string.
///
/// # Safety
/// Always safe to call; returns a pointer to a static null-terminated C string.
#[no_mangle]
pub unsafe extern "C" fn aegis_version() -> *const c_char {
    static VERSION: &[u8] = b"0.1.0\0";
    VERSION.as_ptr() as *const c_char
}

/// Open a read-only Aegis engine instance loaded from a snapshot.
///
/// # Safety
/// Caller must ensure `snapshot_path` and `policy_json` point to valid null-terminated C strings.
/// If `err_buf` is non-null, `err_len` bytes must be writable.
#[no_mangle]
pub unsafe extern "C" fn aegis_open(
    snapshot_path: *const c_char,
    policy_json: *const c_char,
    err_buf: *mut c_char,
    err_len: usize,
) -> *mut AegisEngineHandle {
    if snapshot_path.is_null() || policy_json.is_null() {
        set_error(
            err_buf,
            err_len,
            "Null pointer passed for snapshot_path or policy_json",
        );
        return std::ptr::null_mut();
    }

    let snap_str = match CStr::from_ptr(snapshot_path).to_str() {
        Ok(s) => s,
        Err(e) => {
            set_error(
                err_buf,
                err_len,
                &format!("Invalid UTF-8 in snapshot_path: {e}"),
            );
            return std::ptr::null_mut();
        }
    };

    let pol_str = match CStr::from_ptr(policy_json).to_str() {
        Ok(s) => s,
        Err(e) => {
            set_error(
                err_buf,
                err_len,
                &format!("Invalid UTF-8 in policy_json: {e}"),
            );
            return std::ptr::null_mut();
        }
    };

    let policy: Policy = match serde_json::from_str(pol_str) {
        Ok(p) => p,
        Err(e) => {
            set_error(
                err_buf,
                err_len,
                &format!("Failed to parse policy JSON: {e}"),
            );
            return std::ptr::null_mut();
        }
    };

    let engine = match EngineCore::new(policy, pol_str, None, None, None) {
        Ok(e) => e,
        Err(e) => {
            set_error(
                err_buf,
                err_len,
                &format!("Failed to create EngineCore: {e}"),
            );
            return std::ptr::null_mut();
        }
    };

    let snap_path = Path::new(snap_str);
    if let Err(e) = engine.load_snapshot(snap_path) {
        set_error(err_buf, err_len, &format!("Failed to load snapshot: {e}"));
        return std::ptr::null_mut();
    }

    let boxed = Box::new(AegisEngineHandle { core: engine });
    Box::into_raw(boxed)
}

/// Helper building a RecordBatch from an array of JSON objects.
fn json_to_record_batch(
    policy: &Policy,
    records_val: &serde_json::Value,
) -> Result<RecordBatch, String> {
    let arr = records_val
        .as_array()
        .ok_or_else(|| "records_json must be a JSON array of objects".to_string())?;

    let mut fields = Vec::new();
    let mut columns: Vec<ArrayRef> = Vec::new();

    // Collect all policy QI columns
    for qi in &policy.quasi_identifiers {
        let col_name = &qi.column;
        let mut str_vals: Vec<Option<String>> = Vec::with_capacity(arr.len());
        for row in arr {
            let val_opt = row.get(col_name).and_then(|v| {
                if v.is_null() {
                    None
                } else if let Some(s) = v.as_str() {
                    Some(s.to_string())
                } else {
                    Some(v.to_string())
                }
            });
            str_vals.push(val_opt);
        }
        fields.push(Field::new(col_name, DataType::Utf8, true));
        let arr_ref: ArrayRef = Arc::new(StringArray::from(str_vals));
        columns.push(arr_ref);
    }

    // Include entity_key column if ENTITY subject model
    if let Some(ek_col) = &policy.entity_key {
        if !policy.quasi_identifiers.iter().any(|q| &q.column == ek_col) {
            let mut str_vals: Vec<Option<String>> = Vec::with_capacity(arr.len());
            for row in arr {
                let val_opt = row.get(ek_col).and_then(|v| {
                    if v.is_null() {
                        None
                    } else if let Some(s) = v.as_str() {
                        Some(s.to_string())
                    } else {
                        Some(v.to_string())
                    }
                });
                str_vals.push(val_opt);
            }
            fields.push(Field::new(ek_col, DataType::Utf8, true));
            let arr_ref: ArrayRef = Arc::new(StringArray::from(str_vals));
            columns.push(arr_ref);
        }
    }

    // Include provenance column if configured
    if let Some(prov) = &policy.provenance {
        if !fields.iter().any(|f| f.name() == &prov.column) {
            let mut str_vals: Vec<Option<String>> = Vec::with_capacity(arr.len());
            for row in arr {
                let val_opt = row.get(&prov.column).and_then(|v| {
                    if v.is_null() {
                        None
                    } else if let Some(s) = v.as_str() {
                        Some(s.to_string())
                    } else {
                        Some(v.to_string())
                    }
                });
                str_vals.push(val_opt);
            }
            fields.push(Field::new(&prov.column, DataType::Utf8, true));
            let arr_ref: ArrayRef = Arc::new(StringArray::from(str_vals));
            columns.push(arr_ref);
        }
    }

    let schema = Arc::new(Schema::new(fields));
    RecordBatch::try_new(schema, columns).map_err(|e| format!("Failed to create RecordBatch: {e}"))
}

/// Evaluate a batch of records formatted as a JSON array of objects.
///
/// # Safety
/// Caller must ensure `engine` points to a valid `AegisEngineHandle` allocated by `aegis_open`.
/// `records_json` and `batch_id` must point to valid null-terminated C strings.
/// Any non-null output pointers (`out_verdict`, `out_admitted_count`, etc.) must point to writable memory.
#[no_mangle]
pub unsafe extern "C" fn aegis_evaluate_json(
    engine: *mut AegisEngineHandle,
    records_json: *const c_char,
    batch_id: *const c_char,
    out_verdict: *mut i32,
    out_admitted_count: *mut u32,
    out_quarantined_count: *mut u32,
    err_buf: *mut c_char,
    err_len: usize,
) -> i32 {
    if engine.is_null() || records_json.is_null() || batch_id.is_null() {
        set_error(
            err_buf,
            err_len,
            "Null pointer passed to aegis_evaluate_json",
        );
        return -1;
    }

    let handle = &*engine;

    let rec_str = match CStr::from_ptr(records_json).to_str() {
        Ok(s) => s,
        Err(e) => {
            set_error(
                err_buf,
                err_len,
                &format!("Invalid UTF-8 in records_json: {e}"),
            );
            return -1;
        }
    };

    let bid_str = match CStr::from_ptr(batch_id).to_str() {
        Ok(s) => s,
        Err(e) => {
            set_error(err_buf, err_len, &format!("Invalid UTF-8 in batch_id: {e}"));
            return -1;
        }
    };

    let val: serde_json::Value = match serde_json::from_str(rec_str) {
        Ok(v) => v,
        Err(e) => {
            set_error(
                err_buf,
                err_len,
                &format!("Failed to parse records JSON: {e}"),
            );
            return -1;
        }
    };

    let batch = match json_to_record_batch(&handle.core.policy, &val) {
        Ok(b) => b,
        Err(e) => {
            set_error(err_buf, err_len, &e);
            return -1;
        }
    };

    let opts = EvalOptions {
        batch_id_column: false,
        path: ExecutionPath::Auto,
        small_batch_max_rows: 256,
        release: false,
    };

    let plan = match handle.core.evaluate(&batch, bid_str, &opts) {
        Ok(p) => p,
        Err(e) => {
            set_error(err_buf, err_len, &format!("Evaluation failed: {e}"));
            return -1;
        }
    };

    if !out_verdict.is_null() {
        *out_verdict = match plan.verdict.as_str() {
            "APPROVED" => 0,
            "REFUSED" => 1,
            "PARTIAL" => 2,
            _ => -1,
        };
    }

    if !out_admitted_count.is_null() {
        *out_admitted_count = plan.counts.admitted as u32;
    }

    if !out_quarantined_count.is_null() {
        *out_quarantined_count = plan.counts.quarantined as u32;
    }

    0
}

/// Refresh engine state from a new snapshot file without full re-initialization.
///
/// # Safety
/// Caller must ensure `engine` points to a valid `AegisEngineHandle`.
/// `new_snapshot_path` must point to a valid null-terminated C string.
/// If `err_buf` is non-null, `err_len` bytes must be writable.
#[no_mangle]
pub unsafe extern "C" fn aegis_refresh(
    engine: *mut AegisEngineHandle,
    new_snapshot_path: *const c_char,
    err_buf: *mut c_char,
    err_len: usize,
) -> i32 {
    if engine.is_null() || new_snapshot_path.is_null() {
        set_error(err_buf, err_len, "Null pointer passed to aegis_refresh");
        return -1;
    }

    let handle = &mut *engine;
    let snap_str = match CStr::from_ptr(new_snapshot_path).to_str() {
        Ok(s) => s,
        Err(e) => {
            set_error(
                err_buf,
                err_len,
                &format!("Invalid UTF-8 in snapshot_path: {e}"),
            );
            return -1;
        }
    };

    if let Err(e) = handle.core.load_snapshot(Path::new(snap_str)) {
        set_error(err_buf, err_len, &format!("Failed to load snapshot: {e}"));
        return -1;
    }

    0
}

/// Close and release resources associated with an Aegis engine instance.
///
/// # Safety
/// Caller must ensure `engine` is either null or a valid pointer to an `AegisEngineHandle` allocated by `aegis_open`.
/// The handle must not be used after this call.
#[no_mangle]
pub unsafe extern "C" fn aegis_close(engine: *mut AegisEngineHandle) {
    if !engine.is_null() {
        drop(Box::from_raw(engine));
    }
}
