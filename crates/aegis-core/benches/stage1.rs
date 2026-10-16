use criterion::{black_box, criterion_group, criterion_main, Criterion};
use hashbrown::HashMap;

use aegis_core::stage1::{morton_encode, DimensionDomain, Stage1Index, UnitBounds};
use aegis_core::value::Value;
use aegis_core::Watermark;

fn bench_morton_encoding(c: &mut Criterion) {
    c.bench_function("morton_encode_2d", |b| {
        let coords = [12345u16, 54321u16];
        b.iter(|| {
            black_box(morton_encode(black_box(&coords)));
        })
    });

    c.bench_function("morton_encode_3d", |b| {
        let coords = [12345u16, 54321u16, 33333u16];
        b.iter(|| {
            black_box(morton_encode(black_box(&coords)));
        })
    });

    c.bench_function("quantization_int", |b| {
        let domain = DimensionDomain::Int { lo: 0, hi: 100_000 };
        let key = aegis_core::value::OrderingKey::Int(42_000);
        b.iter(|| {
            black_box(domain.quantize(black_box(key)));
        })
    });
}

fn bench_stage1_query(c: &mut Criterion) {
    let policy_json = r#"{
        "policy_version": "1.0.0",
        "status": "draft",
        "table": {"adapter": "duckdb", "name": "bench_t"},
        "integration_mode": "SDK",
        "mode": "SHADOW",
        "k": 5,
        "subject_model": "EVENT",
        "event_attestation": {"attested_by": "s", "attested_at": "2026-10-15T00:00:00Z", "reason": "r"},
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "score", "type": "integer"}
        ],
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": [],
        "stage1": {
            "enabled": true,
            "cliques": [["age", "score"]]
        }
    }"#;
    let policy = aegis_core::parse_and_validate_policy(policy_json).unwrap();

    let mut units = Vec::with_capacity(1000);
    for i in 0..1000 {
        let mut bounds = HashMap::new();
        bounds.insert(
            "age".to_string(),
            (Some(Value::int(i * 10)), Some(Value::int(i * 10 + 20))),
        );
        bounds.insert(
            "score".to_string(),
            (Some(Value::int(i * 5)), Some(Value::int(i * 5 + 15))),
        );
        units.push(UnitBounds {
            unit_id: format!("u_{i}"),
            row_count: Some(1000),
            bounds,
        });
    }

    let mut stage1 =
        Stage1Index::from_unit_bounds(&policy, units, Watermark::new(1, "W1"), true).unwrap();

    let mut pt_hit = HashMap::new();
    pt_hit.insert("age".to_string(), Value::int(5005));
    pt_hit.insert("score".to_string(), Value::int(2505));

    let mut pt_void = HashMap::new();
    pt_void.insert("age".to_string(), Value::int(999999));
    pt_void.insert("score".to_string(), Value::int(999999));

    c.bench_function("stage1_query_hit", |b| {
        b.iter(|| {
            black_box(stage1.proves_void(black_box(&pt_hit)));
        })
    });

    c.bench_function("stage1_query_void", |b| {
        b.iter(|| {
            black_box(stage1.proves_void(black_box(&pt_void)));
        })
    });
}

criterion_group!(benches, bench_morton_encoding, bench_stage1_query);
criterion_main!(benches);
