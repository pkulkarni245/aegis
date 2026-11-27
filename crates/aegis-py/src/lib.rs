//! PyO3 Python bindings for Aegis Core (AEG-GATE-002, AEG-CON-003, Section 11).

use std::collections::{BTreeMap, HashSet};
use std::path::Path;
use std::sync::Arc;

use arrow_array::builder::StringDictionaryBuilder;
use arrow_array::types::Int8Type;
use arrow_array::{ArrayRef, RecordBatch};
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString};

use aegis_core::engine::EngineCore;
use aegis_core::gate::{EvalOptions, EvaluationPlan, ExecutionPath};
use aegis_core::generalize::{
    check_policy_transition as core_check_transition,
    transform_batch_qis as core_transform_batch_qis,
};
use aegis_core::policy::parse_and_validate_policy;
use aegis_core::value::Value;
use aegis_core::{ingest_array_column, normalize_value, values_to_arrow_array, CoreError};

fn json_value_to_py<'py>(py: Python<'py>, val: &serde_json::Value) -> PyResult<Bound<'py, PyAny>> {
    match val {
        serde_json::Value::Null => Ok(py.None().into_bound(py)),
        serde_json::Value::Bool(b) => Ok(PyBool::new(py, *b).to_owned().into_any()),
        serde_json::Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Ok(PyInt::new(py, i).into_any())
            } else if let Some(u) = n.as_u64() {
                Ok(PyInt::new(py, u as i64).into_any())
            } else if let Some(f) = n.as_f64() {
                Ok(PyFloat::new(py, f).into_any())
            } else {
                Ok(py.None().into_bound(py))
            }
        }
        serde_json::Value::String(s) => Ok(PyString::new(py, s).into_any()),
        serde_json::Value::Array(arr) => {
            let list = PyList::empty(py);
            for item in arr {
                list.append(json_value_to_py(py, item)?)?;
            }
            Ok(list.into_any())
        }
        serde_json::Value::Object(map) => {
            let dict = PyDict::new(py);
            for (k, v) in map {
                dict.set_item(k, json_value_to_py(py, v)?)?;
            }
            Ok(dict.into_any())
        }
    }
}

fn json_value_to_py_dict<'py>(
    py: Python<'py>,
    val: &serde_json::Value,
) -> PyResult<Bound<'py, PyDict>> {
    let dict = PyDict::new(py);
    if let serde_json::Value::Object(map) = val {
        for (k, v) in map {
            dict.set_item(k, json_value_to_py(py, v)?)?;
        }
    }
    Ok(dict)
}

fn array_to_pyarrow<'py>(py: Python<'py>, array: ArrayRef) -> PyResult<Bound<'py, PyAny>> {
    let pyarrow_mod = py.import("pyarrow")?;
    let py_arr = pyo3_arrow::PyArray::from_array_ref(array);
    pyarrow_mod
        .getattr("array")?
        .call1((py_arr.into_pyobject(py)?,))
}

fn batch_to_pyarrow<'py>(py: Python<'py>, batch: RecordBatch) -> PyResult<Bound<'py, PyAny>> {
    pyo3_arrow::PyRecordBatch::new(batch).into_pyarrow(py)
}

fn core_error_to_pyerr(py: Python<'_>, err: CoreError) -> PyErr {
    let exceptions = match py.import("aegis.exceptions") {
        Ok(m) => m,
        Err(e) => return e,
    };
    match err {
        CoreError::PolicyInvalid(errors) => match exceptions.getattr("PolicyValidationError") {
            Ok(cls) => match cls.call1((errors,)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::SchemaMismatch { column, detail } => {
            match exceptions.getattr("SchemaMismatchError") {
                Ok(cls) => match cls.call1((column, detail)) {
                    Ok(inst) => PyErr::from_value(inst),
                    Err(e) => e,
                },
                Err(e) => e,
            }
        }
        CoreError::UnclassifiedColumn {
            columns,
            demographic_hint,
        } => match exceptions.getattr("UnclassifiedColumnError") {
            Ok(cls) => match cls.call1((columns, demographic_hint)) {
                Ok(inst) => {
                    if demographic_hint {
                        if let Ok(alert_cls) =
                            exceptions.getattr("UnregisteredQuasiIdentifierAlert")
                        {
                            if let Ok(alert_inst) = alert_cls.call0() {
                                let _ = inst.setattr("__cause__", alert_inst);
                            }
                        }
                    }
                    PyErr::from_value(inst)
                }
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::ScrubVerification { failures } => {
            match exceptions.getattr("ScrubVerificationError") {
                Ok(cls) => match cls.call1((failures,)) {
                    Ok(inst) => PyErr::from_value(inst),
                    Err(e) => e,
                },
                Err(e) => e,
            }
        }
        CoreError::BatchRejected { reasons } => match exceptions.getattr("BatchRejectedError") {
            Ok(cls) => match cls.call1((reasons,)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::IndexInconsistency { class_count } => {
            match exceptions.getattr("IndexInconsistencyError") {
                Ok(cls) => match cls.call1((class_count,)) {
                    Ok(inst) => PyErr::from_value(inst),
                    Err(e) => e,
                },
                Err(e) => e,
            }
        }
        CoreError::SnapshotFormat(msg) => match exceptions.getattr("SnapshotFormatError") {
            Ok(cls) => match cls.call1((msg,)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::SnapshotCorrupt(msg) => match exceptions.getattr("SnapshotCorruptError") {
            Ok(cls) => match cls.call1((msg,)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::SnapshotPolicyMismatch(msg) => {
            match exceptions.getattr("SnapshotPolicyMismatchError") {
                Ok(cls) => match cls.call1((msg,)) {
                    Ok(inst) => PyErr::from_value(inst),
                    Err(e) => e,
                },
                Err(e) => e,
            }
        }
        CoreError::SpoolFull(msg) => match exceptions.getattr("SpoolFullError") {
            Ok(cls) => match cls.call1((msg,)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::SpoolCrypto(msg) => match exceptions.getattr("SpoolError") {
            Ok(cls) => match cls.call1((msg,)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::KeyMissing { name } => match exceptions.getattr("ConfigurationError") {
            Ok(cls) => match cls.call1((name,)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::MemoryPressure => match exceptions.getattr("MemoryPressureAlert") {
            Ok(cls) => match cls.call0() {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
        CoreError::Internal(msg) | CoreError::InvalidValue(msg) | CoreError::OutOfDomain(msg) => {
            match exceptions.getattr("EngineFaultError") {
                Ok(cls) => match cls.call1((msg,)) {
                    Ok(inst) => PyErr::from_value(inst),
                    Err(e) => e,
                },
                Err(e) => e,
            }
        }
        other => match exceptions.getattr("EngineFaultError") {
            Ok(cls) => match cls.call1((other.to_string(),)) {
                Ok(inst) => PyErr::from_value(inst),
                Err(e) => e,
            },
            Err(e) => e,
        },
    }
}

fn catch_and_map<T, F>(py: Python<'_>, f: F) -> PyResult<T>
where
    F: FnOnce() -> Result<T, CoreError>,
{
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(f)) {
        Ok(Ok(val)) => Ok(val),
        Ok(Err(err)) => Err(core_error_to_pyerr(py, err)),
        Err(panic_payload) => {
            let msg = if let Some(s) = panic_payload.downcast_ref::<&str>() {
                s.to_string()
            } else if let Some(s) = panic_payload.downcast_ref::<String>() {
                s.clone()
            } else {
                "Panic occurred in Rust core".to_string()
            };
            Err(core_error_to_pyerr(py, CoreError::Internal(msg)))
        }
    }
}

fn extract_record_batch(obj: &Bound<'_, PyAny>) -> PyResult<RecordBatch> {
    if let Ok(py_batch) = obj.extract::<pyo3_arrow::PyRecordBatch>() {
        return Ok(py_batch.into_inner());
    }
    if let Ok(py_table) = obj.extract::<pyo3_arrow::PyTable>() {
        let (batches, schema) = py_table.into_inner();
        if batches.is_empty() {
            return Ok(RecordBatch::new_empty(schema));
        }
        if batches.len() == 1 {
            return Ok(batches.into_iter().next().unwrap());
        }
        return arrow_select::concat::concat_batches(&schema, &batches)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()));
    }
    // PyCapsule protocol
    if obj.hasattr("__arrow_c_array__")? {
        let tuple = obj.call_method0("__arrow_c_array__")?;
        let (s_cap, a_cap): (
            Bound<'_, pyo3::types::PyCapsule>,
            Bound<'_, pyo3::types::PyCapsule>,
        ) = tuple.extract()?;
        let py_batch = pyo3_arrow::PyRecordBatch::from_arrow_pycapsule(&s_cap, &a_cap)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        return Ok(py_batch.into_inner());
    }
    // Table/reader to_batches fallback
    if let Ok(batches_obj) = obj.call_method0("to_batches") {
        let batches_list: Vec<pyo3_arrow::PyRecordBatch> = batches_obj.extract()?;
        let rust_batches: Vec<RecordBatch> =
            batches_list.into_iter().map(|b| b.into_inner()).collect();
        if rust_batches.is_empty() {
            let schema_obj = obj.getattr("schema")?;
            let py_schema: pyo3_arrow::PySchema = schema_obj.extract()?;
            return Ok(RecordBatch::new_empty(py_schema.into_inner()));
        }
        if rust_batches.len() == 1 {
            return Ok(rust_batches.into_iter().next().unwrap());
        }
        let schema = rust_batches[0].schema();
        return arrow_select::concat::concat_batches(&schema, &rust_batches)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()));
    }

    Err(pyo3::exceptions::PyTypeError::new_err(
        "Expected Arrow RecordBatch, Table, or ArrowArrayExportable",
    ))
}

fn extract_array(obj: &Bound<'_, PyAny>) -> PyResult<ArrayRef> {
    if let Ok(py_arr) = obj.extract::<pyo3_arrow::PyArray>() {
        return Ok(py_arr.into_inner().0);
    }
    if obj.hasattr("__arrow_c_array__")? {
        let tuple = obj.call_method0("__arrow_c_array__")?;
        let (s_cap, a_cap): (
            Bound<'_, pyo3::types::PyCapsule>,
            Bound<'_, pyo3::types::PyCapsule>,
        ) = tuple.extract()?;
        let py_arr = pyo3_arrow::PyArray::from_arrow_pycapsule(&s_cap, &a_cap)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        return Ok(py_arr.into_inner().0);
    }
    Err(pyo3::exceptions::PyTypeError::new_err(
        "Expected Arrow Array or ArrowArrayExportable",
    ))
}

fn build_dictionary_array(items: &[&str]) -> ArrayRef {
    let mut builder = StringDictionaryBuilder::<Int8Type>::new();
    for &item in items {
        builder.append(item).unwrap();
    }
    Arc::new(builder.finish())
}

#[pyclass]
pub struct Plan {
    pub inner: EvaluationPlan,
}

#[pymethods]
impl Plan {
    #[getter]
    fn batch_id(&self) -> &str {
        &self.inner.batch_id
    }

    #[getter]
    fn base_watermark(&self) -> &str {
        &self.inner.base_watermark
    }

    #[getter]
    fn verdict(&self) -> &str {
        &self.inner.verdict
    }

    #[getter]
    fn row_verdicts<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let strs: Vec<&str> = self
            .inner
            .row_verdict
            .iter()
            .map(|&v| match v {
                1 => "ADMITTED",
                2 => "QUARANTINED",
                3 => "SPOOLED",
                _ => "UNKNOWN",
            })
            .collect();
        let arr = build_dictionary_array(&strs);
        array_to_pyarrow(py, arr)
    }

    #[getter]
    fn row_reasons<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let strs: Vec<&str> = self
            .inner
            .row_reason
            .iter()
            .map(|&r| match r {
                0 => "NONE",
                1 => "BELOW_K",
                2 => "MISSING_ANCHOR",
                3 => "INVALID_VALUE",
                4 => "OUT_OF_DOMAIN",
                5 => "PROVENANCE",
                6 => "BURST",
                7 => "ALL_OR_NOTHING",
                8 => "MEMORY_PRESSURE",
                9 => "DEGRADED_MODE",
                10 => "INDEX_INCONSISTENCY",
                11 => "ENGINE_FAULT",
                12 => "BELOW_L",
                _ => "UNKNOWN",
            })
            .collect();
        let arr = build_dictionary_array(&strs);
        array_to_pyarrow(py, arr)
    }

    #[getter]
    fn admitted<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        match &self.inner.admitted {
            Some(rb) => Ok(Some(batch_to_pyarrow(py, rb.clone())?)),
            None => Ok(None),
        }
    }

    #[getter]
    fn quarantined<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        match &self.inner.quarantined {
            Some(rb) => Ok(Some(batch_to_pyarrow(py, rb.clone())?)),
            None => Ok(None),
        }
    }

    #[getter]
    fn spooled<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        match &self.inner.spooled {
            Some(rb) => Ok(Some(batch_to_pyarrow(py, rb.clone())?)),
            None => Ok(None),
        }
    }

    #[getter]
    fn counts<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let dict = PyDict::new(py);
        for (k, v) in self.inner.counts.to_map() {
            dict.set_item(k, v)?;
        }
        Ok(dict)
    }

    #[getter]
    fn stage_stats<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let dict = PyDict::new(py);
        for (k, v) in self.inner.stage_stats.to_map() {
            dict.set_item(k, v)?;
        }
        Ok(dict)
    }

    #[getter]
    fn elapsed_seconds(&self) -> f64 {
        self.inner.elapsed_seconds
    }
}

#[pyclass]
pub struct Engine {
    inner: Arc<EngineCore>,
}

#[pymethods]
impl Engine {
    #[new]
    #[pyo3(signature = (policy_json, *, audit_key = None, spool_key = None, spool_key_id = None, vault_key = None, vault_key_id = None))]
    #[allow(clippy::too_many_arguments)]
    fn new(
        py: Python<'_>,
        policy_json: &str,
        audit_key: Option<&[u8]>,
        spool_key: Option<&[u8]>,
        spool_key_id: Option<String>,
        vault_key: Option<&[u8]>,
        vault_key_id: Option<String>,
    ) -> PyResult<Self> {
        let audit_32 = match audit_key {
            Some(b) => {
                if b.len() != 32 {
                    return Err(core_error_to_pyerr(
                        py,
                        CoreError::InvalidValue("audit_key must be exactly 32 bytes".to_string()),
                    ));
                }
                let mut arr = [0u8; 32];
                arr.copy_from_slice(b);
                Some(arr)
            }
            None => None,
        };

        let spool_32 = match spool_key {
            Some(b) => {
                if b.len() != 32 {
                    return Err(core_error_to_pyerr(
                        py,
                        CoreError::InvalidValue("spool_key must be exactly 32 bytes".to_string()),
                    ));
                }
                let mut arr = [0u8; 32];
                arr.copy_from_slice(b);
                Some(arr)
            }
            None => None,
        };

        let vault_32 = match vault_key {
            Some(b) => {
                if b.len() != 32 {
                    return Err(core_error_to_pyerr(
                        py,
                        CoreError::InvalidValue("vault_key must be exactly 32 bytes".to_string()),
                    ));
                }
                let mut arr = [0u8; 32];
                arr.copy_from_slice(b);
                Some(arr)
            }
            None => None,
        };

        catch_and_map(py, || {
            let policy = parse_and_validate_policy(policy_json)?;
            let core = EngineCore::new(policy, policy_json, audit_32, spool_32, spool_key_id)?;
            if vault_32.is_some() || vault_key_id.is_some() {
                core.set_vault_key(vault_32, vault_key_id);
            }
            Ok(Self {
                inner: Arc::new(core),
            })
        })
    }

    #[pyo3(signature = (vault_key = None, vault_key_id = None))]
    fn set_vault_key(
        &self,
        py: Python<'_>,
        vault_key: Option<&[u8]>,
        vault_key_id: Option<String>,
    ) -> PyResult<()> {
        let vault_32 = match vault_key {
            Some(b) => {
                if b.len() != 32 {
                    return Err(core_error_to_pyerr(
                        py,
                        CoreError::InvalidValue("vault_key must be exactly 32 bytes".to_string()),
                    ));
                }
                let mut arr = [0u8; 32];
                arr.copy_from_slice(b);
                Some(arr)
            }
            None => None,
        };
        self.inner.set_vault_key(vault_32, vault_key_id);
        Ok(())
    }

    fn build_begin(&self, watermark: &str) {
        self.inner.build_begin(watermark);
    }

    fn build_feed(&self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<()> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        catch_and_map(py, move || py.detach(move || inner.build_feed(&rb)))
    }

    fn build_finish<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let inner = self.inner.clone();
        let report = catch_and_map(py, move || py.detach(move || inner.build_finish()))?;
        let json_val = serde_json::to_value(&report)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        json_value_to_py_dict(py, &json_val)
    }

    #[pyo3(signature = (watermark, inserted = None, deleted = None))]
    fn apply_changes<'py>(
        &self,
        py: Python<'py>,
        watermark: &str,
        inserted: Option<&Bound<'_, PyAny>>,
        deleted: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Bound<'py, pyo3::types::PyList>> {
        let ins_rb = match inserted {
            Some(b) => Some(extract_record_batch(b)?),
            None => None,
        };
        let del_rb = match deleted {
            Some(b) => Some(extract_record_batch(b)?),
            None => None,
        };
        let inner = self.inner.clone();
        let wm = watermark.to_string();
        let erosions = catch_and_map(py, move || {
            py.detach(move || inner.apply_changes(&wm, ins_rb.as_ref(), del_rb.as_ref()))
        })?;
        let list = pyo3::types::PyList::empty(py);
        for rec in erosions {
            let d = pyo3::types::PyDict::new(py);
            d.set_item("class_id", rec.class_id)?;
            d.set_item("previous_count", rec.previous_count)?;
            d.set_item("current_count", rec.current_count)?;
            d.set_item("watermark", rec.watermark)?;
            d.set_item("created_at", rec.created_at)?;
            list.append(d)?;
        }
        Ok(list)
    }

    #[pyo3(signature = (batch, watermark))]
    fn retract<'py>(
        &self,
        py: Python<'py>,
        batch: &Bound<'_, PyAny>,
        watermark: &str,
    ) -> PyResult<Bound<'py, pyo3::types::PyList>> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        let wm = watermark.to_string();
        let erosions = catch_and_map(py, move || py.detach(move || inner.retract(&rb, &wm)))?;
        let list = pyo3::types::PyList::empty(py);
        for rec in erosions {
            let d = pyo3::types::PyDict::new(py);
            d.set_item("class_id", rec.class_id)?;
            d.set_item("previous_count", rec.previous_count)?;
            d.set_item("current_count", rec.current_count)?;
            d.set_item("watermark", rec.watermark)?;
            d.set_item("created_at", rec.created_at)?;
            list.append(d)?;
        }
        Ok(list)
    }

    #[pyo3(signature = (batch))]
    fn undo_retract(&self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<()> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        catch_and_map(py, move || py.detach(move || inner.undo_retract(&rb)))
    }

    fn open_erosion_events<'py>(
        &self,
        py: Python<'py>,
    ) -> PyResult<Bound<'py, pyo3::types::PyList>> {
        let inner = self.inner.clone();
        let erosions = catch_and_map(py, move || {
            py.detach(move || Ok(inner.open_erosion_events()))
        })?;
        let list = pyo3::types::PyList::empty(py);
        for rec in erosions {
            let d = pyo3::types::PyDict::new(py);
            d.set_item("class_id", rec.class_id)?;
            d.set_item("previous_count", rec.previous_count)?;
            d.set_item("current_count", rec.current_count)?;
            d.set_item("watermark", rec.watermark)?;
            d.set_item("created_at", rec.created_at)?;
            list.append(d)?;
        }
        Ok(list)
    }

    fn clear_erosion_events(&self, py: Python<'_>) -> PyResult<()> {
        let inner = self.inner.clone();
        catch_and_map(py, move || {
            py.detach(move || {
                inner.clear_erosion_events();
                Ok(())
            })
        })
    }

    fn write_snapshot<'py>(&self, py: Python<'py>, path: &str) -> PyResult<Bound<'py, PyDict>> {
        let inner = self.inner.clone();
        let p = Path::new(path).to_path_buf();
        let header = catch_and_map(py, move || py.detach(move || inner.write_snapshot(&p)))?;
        let json_val = serde_json::to_value(&header)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        json_value_to_py_dict(py, &json_val)
    }

    fn load_snapshot<'py>(&self, py: Python<'py>, path: &str) -> PyResult<Bound<'py, PyDict>> {
        let inner = self.inner.clone();
        let p = Path::new(path).to_path_buf();
        let header = catch_and_map(py, move || py.detach(move || inner.load_snapshot(&p)))?;
        let json_val = serde_json::to_value(&header)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        json_value_to_py_dict(py, &json_val)
    }

    #[staticmethod]
    fn read_snapshot_header<'py>(py: Python<'py>, path: &str) -> PyResult<Bound<'py, PyDict>> {
        let p = Path::new(path).to_path_buf();
        let header = catch_and_map(py, move || {
            py.detach(move || EngineCore::read_snapshot_header(&p))
        })?;
        let json_val = serde_json::to_value(&header)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        json_value_to_py_dict(py, &json_val)
    }

    fn set_stage1_bounds(
        &self,
        py: Python<'_>,
        watermark: &str,
        bounds: &Bound<'_, PyAny>,
        coverage_ok: bool,
    ) -> PyResult<()> {
        let rb = extract_record_batch(bounds)?;
        let inner = self.inner.clone();
        let wm = watermark.to_string();
        catch_and_map(py, move || {
            py.detach(move || inner.set_stage1_bounds(&wm, &rb, coverage_ok))
        })
    }

    fn stage1_status<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let status = self.inner.stage1_status();
        let json_val = serde_json::to_value(&status)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        json_value_to_py_dict(py, &json_val)
    }

    fn corrupt_trie_for_tests(
        &self,
        py: Python<'_>,
        batch: &Bound<'_, PyAny>,
        delta: u32,
    ) -> PyResult<()> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        catch_and_map(py, move || {
            py.detach(move || inner.corrupt_trie_for_tests(&rb, delta))
        })
    }

    fn morton_sort_indices(
        &self,
        py: Python<'_>,
        batch: &Bound<'_, PyAny>,
    ) -> PyResult<Vec<usize>> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        catch_and_map(py, move || {
            py.detach(move || inner.morton_sort_indices(&rb))
        })
    }

    fn query_class_counts(
        &self,
        py: Python<'_>,
        batch: &Bound<'_, PyAny>,
    ) -> PyResult<Vec<(String, u32)>> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        catch_and_map(py, move || py.detach(move || inner.query_class_counts(&rb)))
    }

    fn trie_classes(&self) -> u64 {
        self.inner.trie_classes()
    }

    fn export_class_counts(&self, py: Python<'_>) -> PyResult<Vec<(String, u32)>> {
        let inner = self.inner.clone();
        catch_and_map(py, move || {
            py.detach(move || Ok(inner.export_class_counts()))
        })
    }

    fn export_trie_snapshot_classes<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyList>> {
        let inner = self.inner.clone();
        let rows = catch_and_map(py, move || {
            py.detach(move || Ok(inner.export_trie_snapshot_classes()))
        })?;
        let out = PyList::empty(py);
        for (cid, vals, cnt, eff_l) in rows {
            let d = PyDict::new(py);
            d.set_item("class_id", cid)?;
            d.set_item("count", cnt)?;
            d.set_item(
                "effective_l",
                if eff_l.is_finite() { Some(eff_l) } else { None },
            )?;
            let py_vals = PyList::empty(py);
            for v in vals {
                let pv: Bound<'py, PyAny> = match v {
                    Value::Null => py.None().into_bound(py),
                    Value::Bool(b) => PyBool::new(py, b).to_owned().into_any(),
                    Value::Int(i) => PyInt::new(py, i).into_any(),
                    Value::Float(f) => PyFloat::new(py, f.as_f64()).into_any(),
                    Value::Decimal(dec, scale) => {
                        let div = 10f64.powi(scale as i32);
                        PyFloat::new(py, (dec as f64) / div).into_any()
                    }
                    Value::Date(days) => PyInt::new(py, days as i64).into_any(),
                    Value::Timestamp(ts) => PyInt::new(py, ts).into_any(),
                    Value::Str(s) => PyString::new(py, &s).into_any(),
                };
                py_vals.append(pv)?;
            }
            d.set_item("qi_values", py_vals)?;
            out.append(d)?;
        }
        Ok(out)
    }

    #[pyo3(signature = (batch, keyring, revoked_windows = None))]
    fn decrypt_quarantine_vault<'py>(
        &self,
        py: Python<'py>,
        batch: &Bound<'_, PyAny>,
        keyring: &Bound<'_, PyDict>,
        revoked_windows: Option<Vec<u64>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let rb = extract_record_batch(batch)?;
        let mut rust_keyring: BTreeMap<String, [u8; 32]> = BTreeMap::new();
        for (k_obj, v_obj) in keyring.iter() {
            let kid: String = k_obj.extract()?;
            let kbytes: Vec<u8> = v_obj.extract()?;
            if kbytes.len() != 32 {
                return Err(core_error_to_pyerr(
                    py,
                    CoreError::InvalidValue(format!("Vault key '{kid}' must be 32 bytes")),
                ));
            }
            let mut arr = [0u8; 32];
            arr.copy_from_slice(&kbytes);
            rust_keyring.insert(kid, arr);
        }
        let revoked_set: HashSet<u64> = revoked_windows.unwrap_or_default().into_iter().collect();
        let inner = self.inner.clone();
        let dec_rb = catch_and_map(py, move || {
            py.detach(move || inner.decrypt_quarantine_vault(&rb, &rust_keyring, &revoked_set))
        })?;
        batch_to_pyarrow(py, dec_rb)
    }

    #[pyo3(signature = (batch, batch_id, *, batch_id_column = false, path = "auto", release = false))]
    fn evaluate(
        &self,
        py: Python<'_>,
        batch: &Bound<'_, PyAny>,
        batch_id: &str,
        batch_id_column: bool,
        path: &str,
        release: bool,
    ) -> PyResult<Plan> {
        let rb = extract_record_batch(batch)?;
        let exec_path = match path.to_ascii_lowercase().as_str() {
            "small" => ExecutionPath::Small,
            "large" => ExecutionPath::Large,
            _ => ExecutionPath::Auto,
        };
        let opts = EvalOptions {
            batch_id_column,
            path: exec_path,
            small_batch_max_rows: 256,
            release,
        };
        let inner = self.inner.clone();
        let b_id = batch_id.to_string();
        let plan = catch_and_map(py, move || {
            py.detach(move || inner.evaluate(&rb, &b_id, &opts))
        })?;
        Ok(Plan { inner: plan })
    }

    fn validate_plan(&self, py: Python<'_>, plan: &Plan) -> PyResult<()> {
        let inner = self.inner.clone();
        let p = plan.inner.clone();
        catch_and_map(py, move || inner.validate_plan(&p))
    }

    fn apply(&self, py: Python<'_>, plan: &Plan, new_watermark: &str) -> PyResult<Vec<String>> {
        let inner = self.inner.clone();
        let p = plan.inner.clone();
        let wm = new_watermark.to_string();
        catch_and_map(py, move || py.detach(move || inner.apply(&p, &wm)))
    }

    fn quarantine_load(&self, py: Python<'_>, batch: &Bound<'_, PyAny>) -> PyResult<usize> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        catch_and_map(py, move || py.detach(move || inner.quarantine_load(&rb)))
    }

    #[pyo3(signature = (class_ids=None))]
    fn release_ready(
        &self,
        py: Python<'_>,
        class_ids: Option<Vec<String>>,
    ) -> PyResult<Vec<String>> {
        let inner = self.inner.clone();
        catch_and_map(py, move || {
            py.detach(move || inner.release_ready(class_ids.as_deref()))
        })
    }

    fn quarantine_remove(&self, py: Python<'_>, class_id: &str) -> PyResult<Option<usize>> {
        let inner = self.inner.clone();
        let cid = class_id.to_string();
        catch_and_map(py, move || {
            py.detach(move || Ok(inner.quarantine_remove(&cid)))
        })
    }

    fn watermark(&self) -> String {
        self.inner.watermark()
    }

    #[pyo3(signature = (watermark))]
    fn set_watermark(&self, watermark: &str) {
        self.inner.set_watermark(watermark);
    }

    fn sequence(&self) -> u64 {
        self.inner.sequence()
    }

    fn degraded(&self) -> Option<String> {
        self.inner.degraded()
    }

    fn enter_degraded(&self, reason: &str) {
        self.inner.enter_degraded(reason);
    }

    fn leave_degraded(&self) {
        self.inner.leave_degraded();
    }

    fn metrics<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let m = self.inner.metrics();
        let dict = PyDict::new(py);
        for (k, v) in m {
            dict.set_item(k, v)?;
        }
        Ok(dict)
    }

    fn memory_bytes(&self) -> usize {
        self.inner.memory_bytes()
    }

    fn policy_hash(&self) -> &str {
        self.inner.policy_hash()
    }

    fn schema_signature(&self) -> &str {
        self.inner.schema_signature()
    }

    fn spool_write(
        &self,
        py: Python<'_>,
        directory: &str,
        batch: &Bound<'_, PyAny>,
        batch_id: &str,
        reason: &str,
    ) -> PyResult<String> {
        let rb = extract_record_batch(batch)?;
        let inner = self.inner.clone();
        let dir = Path::new(directory).to_path_buf();
        let b_id = batch_id.to_string();
        let r_str = reason.to_string();
        catch_and_map(py, move || {
            py.detach(move || inner.spool_write(&dir, &rb, &b_id, &r_str))
        })
    }

    fn spool_read<'py>(
        &self,
        py: Python<'py>,
        path: &str,
    ) -> PyResult<(Bound<'py, PyDict>, Bound<'py, PyAny>)> {
        let inner = self.inner.clone();
        let p = Path::new(path).to_path_buf();
        let (header_map, rb) = catch_and_map(py, move || py.detach(move || inner.spool_read(&p)))?;

        let json_val = serde_json::to_value(&header_map)
            .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
        let py_dict = json_value_to_py_dict(py, &json_val)?;

        let py_batch = batch_to_pyarrow(py, rb)?;
        Ok((py_dict, py_batch))
    }

    fn spool_bytes(&self, py: Python<'_>, directory: &str) -> PyResult<u64> {
        let inner = self.inner.clone();
        let dir = Path::new(directory).to_path_buf();
        Ok(py.detach(move || inner.spool_bytes(&dir)))
    }
}

#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

#[pyfunction]
fn validate_policy(policy_json: &str) -> Vec<String> {
    match parse_and_validate_policy(policy_json) {
        Ok(_) => Vec::new(),
        Err(CoreError::PolicyInvalid(errors)) => errors,
        Err(e) => vec![e.to_string()],
    }
}

#[pyfunction]
fn compute_policy_hash(policy_json: &str) -> PyResult<String> {
    aegis_core::compute_policy_hash(policy_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))
}

#[pyfunction]
fn compute_schema_signature(policy_json: &str) -> PyResult<String> {
    let policy = parse_and_validate_policy(policy_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    Ok(aegis_core::compute_schema_signature(&policy))
}

#[pyfunction]
#[pyo3(signature = (policy_json, batch, enforce = false))]
fn verify_identifiers(
    policy_json: &str,
    batch: pyo3_arrow::PyRecordBatch,
    enforce: bool,
) -> PyResult<Vec<(String, String, usize)>> {
    let policy = parse_and_validate_policy(policy_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    let verifier = aegis_core::IdentifierVerifier::compile(&policy)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    let record_batch: RecordBatch = batch.into_inner();
    verifier
        .verify_batch(&record_batch, enforce)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))
}

#[pyfunction]
fn compute_class_id(audit_key_b64: &str, canonical_bytes: &[u8]) -> PyResult<String> {
    aegis_core::compute_class_id_from_b64(audit_key_b64, canonical_bytes)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))
}

#[pyfunction]
fn hash_entity_token(token: &str) -> u128 {
    aegis_core::hash_entity_token(token)
}

#[pyfunction]
fn normalize_for_tests<'py>(
    py: Python<'py>,
    policy_json: &str,
    column: &str,
    values: &Bound<'_, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let array = extract_array(values)?;
    let out_arr = catch_and_map(py, || {
        let policy = parse_and_validate_policy(policy_json)?;
        let qi = policy
            .quasi_identifiers
            .iter()
            .find(|q| q.column == column)
            .ok_or_else(|| {
                CoreError::InvalidValue(format!("Column '{column}' is not a quasi-identifier"))
            })?;
        let raw_vals = ingest_array_column(&array, qi.qi_type, &qi.column)?;
        let mut norm_vals = Vec::with_capacity(raw_vals.len());
        for res in raw_vals {
            let val = res?;
            let norm = normalize_value(&val, qi.normalize.as_ref())?;
            norm_vals.push(norm);
        }
        let out = values_to_arrow_array(&norm_vals, array.data_type())?;
        Ok(out)
    })?;
    array_to_pyarrow(py, out_arr)
}

#[pyfunction]
fn check_policy_transition<'py>(
    py: Python<'py>,
    old_policy_json: &str,
    new_policy_json: &str,
) -> PyResult<Bound<'py, PyDict>> {
    let report = catch_and_map(py, || {
        let old_p = parse_and_validate_policy(old_policy_json)?;
        let new_p = parse_and_validate_policy(new_policy_json)?;
        Ok(core_check_transition(&old_p, &new_p))
    })?;
    let json_val = serde_json::to_value(&report)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    json_value_to_py_dict(py, &json_val)
}

#[pyfunction]
fn transform_batch_qis<'py>(
    py: Python<'py>,
    policy_json: &str,
    batch: &Bound<'_, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let rb = extract_record_batch(batch)?;
    let out_rb = catch_and_map(py, || {
        let policy = parse_and_validate_policy(policy_json)?;
        py.detach(move || core_transform_batch_qis(&rb, &policy))
    })?;
    batch_to_pyarrow(py, out_rb)
}

#[pymodule]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<Engine>()?;
    m.add_class::<Plan>()?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(validate_policy, m)?)?;
    m.add_function(wrap_pyfunction!(compute_policy_hash, m)?)?;
    m.add_function(wrap_pyfunction!(compute_schema_signature, m)?)?;
    m.add_function(wrap_pyfunction!(verify_identifiers, m)?)?;
    m.add_function(wrap_pyfunction!(compute_class_id, m)?)?;
    m.add_function(wrap_pyfunction!(hash_entity_token, m)?)?;
    m.add_function(wrap_pyfunction!(normalize_for_tests, m)?)?;
    m.add_function(wrap_pyfunction!(check_policy_transition, m)?)?;
    m.add_function(wrap_pyfunction!(transform_batch_qis, m)?)?;
    Ok(())
}
