//! Gate evaluation Criterion benchmarks for small and large execution paths (AEG-PERF-001, AEG-PERF-002, LLR-GATE-005).

use std::sync::Arc;

use arrow_array::{ArrayRef, Int64Array, RecordBatch, StringArray};
use arrow_schema::{DataType, Field, Schema};
use criterion::{black_box, criterion_group, criterion_main, Criterion};

use aegis_core::engine::EngineCore;
use aegis_core::gate::{EvalOptions, ExecutionPath};

fn build_batch(num_rows: usize) -> RecordBatch {
    let schema = Arc::new(Schema::new(vec![
        Field::new("age", DataType::Int64, false),
        Field::new("zip3", DataType::Utf8, false),
        Field::new("dept", DataType::Utf8, false),
        Field::new("subject_token", DataType::Utf8, false),
        Field::new("diagnosis", DataType::Utf8, false),
    ]));

    let mut ages = Vec::with_capacity(num_rows);
    let mut zips = Vec::with_capacity(num_rows);
    let mut depts = Vec::with_capacity(num_rows);
    let mut tokens = Vec::with_capacity(num_rows);
    let mut diags = Vec::with_capacity(num_rows);

    for i in 0..num_rows {
        ages.push(20 + (i % 50) as i64);
        zips.push(format!("{:03}", 100 + (i % 20)));
        depts.push(format!("dept_{}", i % 5));
        tokens.push(format!("tok_{i:08x}"));
        diags.push("routine".to_string());
    }

    RecordBatch::try_new(
        schema,
        vec![
            Arc::new(Int64Array::from(ages)) as ArrayRef,
            Arc::new(StringArray::from(zips)) as ArrayRef,
            Arc::new(StringArray::from(depts)) as ArrayRef,
            Arc::new(StringArray::from(tokens)) as ArrayRef,
            Arc::new(StringArray::from(diags)) as ArrayRef,
        ],
    )
    .expect("valid benchmark RecordBatch")
}

fn setup_engine() -> EngineCore {
    let policy_json = r#"{
        "policy_version": "1.0.0",
        "status": "approved",
        "table": {"adapter": "memory", "name": "bench_gate"},
        "integration_mode": "SDK",
        "mode": "ENFORCE",
        "enforcement": {
            "approved_by": "bench@aegis",
            "approved_at": "2026-10-16T00:00:00Z",
            "strict_enforcement": true
        },
        "k": 5,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "bench_steward",
            "attested_at": "2026-10-16T00:00:00Z",
            "reason": "Criterion gate benchmark"
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip3", "type": "string"},
            {"column": "dept", "type": "string"}
        ],
        "identifiers": [
            {"column": "subject_token", "form": "KEYED_TOKEN"}
        ],
        "operational_columns": [],
        "sensitive_columns": ["diagnosis"]
    }"#;

    let policy = aegis_core::parse_and_validate_policy(policy_json).expect("valid policy");
    let engine = EngineCore::new(policy, policy_json, None, None, None).expect("valid engine");
    let baseline = build_batch(10_000);
    engine.build_begin("wm-bench-0");
    engine.build_feed(&baseline).unwrap();
    engine.build_finish().unwrap();
    engine
}

fn bench_gate_evaluate(c: &mut Criterion) {
    let engine = setup_engine();
    let small_batch = build_batch(100);
    let large_batch = build_batch(1_000);

    let small_opts = EvalOptions {
        batch_id_column: false,
        path: ExecutionPath::Small,
        small_batch_max_rows: 256,
        release: false,
    };
    let large_opts = EvalOptions {
        batch_id_column: false,
        path: ExecutionPath::Large,
        small_batch_max_rows: 256,
        release: false,
    };

    c.bench_function("gate_evaluate_small_100", |b| {
        b.iter(|| {
            black_box(
                engine
                    .evaluate(black_box(&small_batch), "bench_small", &small_opts)
                    .unwrap(),
            );
        })
    });

    c.bench_function("gate_evaluate_large_1000", |b| {
        b.iter(|| {
            black_box(
                engine
                    .evaluate(black_box(&large_batch), "bench_large", &large_opts)
                    .unwrap(),
            );
        })
    });
}

criterion_group!(benches, bench_gate_evaluate);
criterion_main!(benches);
