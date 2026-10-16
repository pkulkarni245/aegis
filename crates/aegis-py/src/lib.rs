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

#[pymodule]
fn _core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(validate_policy, m)?)?;
    m.add_function(wrap_pyfunction!(compute_policy_hash, m)?)?;
    m.add_function(wrap_pyfunction!(compute_schema_signature, m)?)?;
    Ok(())
}
