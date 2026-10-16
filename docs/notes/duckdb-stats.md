# DuckDB Storage Info Probe Notes

Probed against DuckDB 1.5.6 on Linux x86_64.

## `pragma_storage_info('<table>')` Output Format

Columns returned by `pragma_storage_info`:
- `row_group_id`: BIGINT (0-indexed row group id)
- `column_name`: VARCHAR (table column name)
- `column_id`: BIGINT
- `column_path`: VARCHAR
- `segment_id`: BIGINT
- `segment_type`: VARCHAR (e.g. `INTEGER`, `VARCHAR`, `VALIDITY`)
- `start`: BIGINT
- `count`: BIGINT (number of values in this segment)
- `compression`: VARCHAR
- `stats`: VARCHAR formatted string, e.g.:
  - `[Min: 20, Max: 30][Has Null: false, Has No Null: true]`
  - `[Min: Alice, Max: Bob, Has Unicode: false, Max String Length: 5][Has Null: false, Has No Null: true]`
  - `[Has Null: false, Has No Null: true]` for VALIDITY segments
- `has_updates`: BOOLEAN
- `persistent`: BOOLEAN
- `block_id`: BIGINT
- `block_offset`: BIGINT
- `segment_info`: VARCHAR
- `additional_block_ids`: VARCHAR

## Parsing Rules for Aegis Stage 1 Bounds
1. Filter out `segment_type == 'VALIDITY'`.
2. Group by `row_group_id` and `column_name`.
3. From `stats`, extract `Min: <val>` and `Max: <val>` using regular expression `\[Min:\s*(.*?),\s*Max:\s*(.*?)(\]|,)`.
4. Segment count for a data column gives the row count of that row group.
5. If sum of row counts equals total table count, `coverage_ok = true`.
