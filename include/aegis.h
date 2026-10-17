/*
 * Aegis C ABI Header (AEG-ADP-040)
 * Mode M4: Oracle in-database callout and external C integration.
 */

#ifndef AEGIS_H
#define AEGIS_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Opaque handle to Aegis engine instance */
typedef struct aegis_engine aegis_engine_t;

/* Verdict enumeration */
typedef enum {
    AEGIS_VERDICT_APPROVED = 0,
    AEGIS_VERDICT_REFUSED = 1,
    AEGIS_VERDICT_PARTIAL = 2,
    AEGIS_VERDICT_ERROR = -1
} aegis_verdict_t;

/*
 * Returns the Aegis library semantic version string.
 */
const char* aegis_version(void);

/*
 * Open a read-only Aegis engine instance loaded from a snapshot.
 *
 * Parameters:
 *   snapshot_path: Path to the .aegissnap binary snapshot file.
 *   policy_json: JSON string of the Aegis policy.
 *   err_buf: Optional buffer to receive error message on failure.
 *   err_len: Length of err_buf in bytes.
 *
 * Returns:
 *   Pointer to engine instance on success, NULL on failure.
 */
aegis_engine_t* aegis_open(
    const char* snapshot_path,
    const char* policy_json,
    char* err_buf,
    size_t err_len
);

/*
 * Evaluate a batch of records formatted as a JSON array of objects.
 *
 * Parameters:
 *   engine: Non-null engine handle.
 *   records_json: JSON string representing an array of row objects.
 *   batch_id: Unique batch identifier string.
 *   out_verdict: Pointer to receive the overall verdict code.
 *   out_admitted_count: Pointer to receive count of admitted rows.
 *   out_quarantined_count: Pointer to receive count of quarantined rows.
 *   err_buf: Optional buffer to receive error message on failure.
 *   err_len: Length of err_buf in bytes.
 *
 * Returns:
 *   0 on success, non-zero on failure.
 */
int aegis_evaluate_json(
    aegis_engine_t* engine,
    const char* records_json,
    const char* batch_id,
    int32_t* out_verdict,
    uint32_t* out_admitted_count,
    uint32_t* out_quarantined_count,
    char* err_buf,
    size_t err_len
);

/*
 * Refresh engine state from a new snapshot file without full re-initialization.
 *
 * Parameters:
 *   engine: Non-null engine handle.
 *   new_snapshot_path: Path to the updated .aegissnap file.
 *   err_buf: Optional buffer to receive error message on failure.
 *   err_len: Length of err_buf in bytes.
 *
 * Returns:
 *   0 on success, non-zero on failure.
 */
int aegis_refresh(
    aegis_engine_t* engine,
    const char* new_snapshot_path,
    char* err_buf,
    size_t err_len
);

/*
 * Close and release resources associated with an Aegis engine instance.
 *
 * Parameters:
 *   engine: Engine handle (safe to pass NULL).
 */
void aegis_close(aegis_engine_t* engine);

#ifdef __cplusplus
}
#endif

#endif /* AEGIS_H */
