//! Stage 2 prefix trie vs packed-key hash map baseline benchmark (AEG-IDX-005, LLR-TRIE-008).

use criterion::{black_box, criterion_group, criterion_main, Criterion};

use aegis_core::class_key::ClassKey;
use aegis_core::hashed_baseline::HashedBaseline;
use aegis_core::trie::Trie;

fn generate_synthetic_keys(num_keys: usize, d: usize) -> Vec<ClassKey> {
    let mut keys = Vec::with_capacity(num_keys);
    for i in 0..num_keys {
        let mut k = ClassKey::new();
        for lvl in 0..d {
            let code = ((i * (lvl + 1) * 31) % 1000) as u32;
            k.push(code);
        }
        keys.push(k);
    }
    keys
}

fn bench_lookup(c: &mut Criterion) {
    let mut group = c.benchmark_group("stage2_lookup");
    let d = 3;
    let num_keys = 10_000;
    let keys = generate_synthetic_keys(num_keys, d);

    // Populate Trie
    let mut trie = Trie::new(vec![0, 1, 2], 512 * 1024 * 1024);
    for k in &keys {
        trie.insert_or_add(k, 1).unwrap();
    }

    // Populate HashedBaseline (16 bits each for d=3 QIs = 48 bits <= 128)
    let mut baseline = HashedBaseline::new(vec![16, 16, 16]);
    for k in &keys {
        baseline.insert_or_add(k, 1);
    }

    println!(
        "Stage 2 Memory Comparison ({} classes): Trie = {} bytes, HashedBaseline = {} bytes",
        num_keys,
        trie.memory_bytes(),
        baseline.memory_bytes()
    );

    group.bench_function("trie_lookup", |b| {
        let mut idx = 0;
        b.iter(|| {
            let key = &keys[idx % num_keys];
            idx += 1;
            black_box(trie.lookup(black_box(key)))
        });
    });

    group.bench_function("baseline_lookup", |b| {
        let mut idx = 0;
        b.iter(|| {
            let key = &keys[idx % num_keys];
            idx += 1;
            black_box(baseline.lookup(black_box(key)))
        });
    });

    group.finish();
}

fn bench_insert(c: &mut Criterion) {
    let mut group = c.benchmark_group("stage2_insert");
    let d = 3;
    let keys = generate_synthetic_keys(1_000, d);

    group.bench_function("trie_insert", |b| {
        b.iter(|| {
            let mut trie = Trie::new(vec![0, 1, 2], 512 * 1024 * 1024);
            for k in &keys {
                black_box(trie.insert_or_add(black_box(k), 1).unwrap());
            }
        });
    });

    group.bench_function("baseline_insert", |b| {
        b.iter(|| {
            let mut baseline = HashedBaseline::new(vec![16, 16, 16]);
            for k in &keys {
                black_box(baseline.insert_or_add(black_box(k), 1));
            }
        });
    });

    group.finish();
}

criterion_group!(benches, bench_lookup, bench_insert);
criterion_main!(benches);
