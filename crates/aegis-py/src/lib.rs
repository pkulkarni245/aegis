use pyo3::prelude::*;

#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

#[pyfunction]
fn validate_policy(policy_json: &str) -> Vec<String> {
    match aegis_core::parse_and_validate_policy(policy_json) {
        Ok(_) => Vec::new(),
        Err(aegis_core::CoreError::PolicyInvalid(errors)) => errors,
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
    let policy = aegis_core::parse_and_validate_policy(policy_json)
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
    let policy = aegis_core::parse_and_validate_policy(policy_json)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    let verifier = aegis_core::IdentifierVerifier::compile(&policy)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    let record_batch: arrow_array::RecordBatch = batch.into_inner();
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

#[pymodule]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(validate_policy, m)?)?;
    m.add_function(wrap_pyfunction!(compute_policy_hash, m)?)?;
    m.add_function(wrap_pyfunction!(compute_schema_signature, m)?)?;
    m.add_function(wrap_pyfunction!(verify_identifiers, m)?)?;
    m.add_function(wrap_pyfunction!(compute_class_id, m)?)?;
    m.add_function(wrap_pyfunction!(hash_entity_token, m)?)?;
    Ok(())
}
