/*
 * C ABI test harness verifying aegis C interface per AEG-ADP-040.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include "aegis.h"

int main(int argc, char** argv) {
    const char* version = aegis_version();
    printf("Aegis version: %s\n", version);
    assert(version != NULL);
    assert(strcmp(version, "0.1.0") == 0);

    /* Test null pointer handling */
    char err_buf[256] = {0};
    aegis_engine_t* null_eng = aegis_open(NULL, NULL, err_buf, sizeof(err_buf));
    assert(null_eng == NULL);
    assert(strlen(err_buf) > 0);
    printf("Null open correctly failed with: %s\n", err_buf);

    /* If snapshot and policy arguments are provided, test evaluation */
    if (argc >= 3) {
        const char* snapshot_path = argv[1];
        const char* policy_path = argv[2];

        FILE* pf = fopen(policy_path, "rb");
        if (!pf) {
            fprintf(stderr, "Could not open policy file: %s\n", policy_path);
            return 1;
        }
        fseek(pf, 0, SEEK_END);
        long len = ftell(pf);
        fseek(pf, 0, SEEK_SET);
        char* policy_json = (char*)malloc(len + 1);
        if (!policy_json) {
            fclose(pf);
            return 1;
        }
        size_t read_bytes = fread(policy_json, 1, len, pf);
        policy_json[read_bytes] = '\0';
        fclose(pf);

        err_buf[0] = '\0';
        aegis_engine_t* eng = aegis_open(snapshot_path, policy_json, err_buf, sizeof(err_buf));
        if (!eng) {
            fprintf(stderr, "Failed to open engine: %s\n", err_buf);
            free(policy_json);
            return 1;
        }
        printf("Engine loaded successfully from %s\n", snapshot_path);

        /* Evaluate sample JSON batch */
        const char* sample_batch = "[{\"zip\": \"10001\", \"age\": \"30\"}]";
        int32_t verdict = -1;
        uint32_t admitted = 0;
        uint32_t quarantined = 0;
        int rc = aegis_evaluate_json(
            eng,
            sample_batch,
            "c_batch_1",
            &verdict,
            &admitted,
            &quarantined,
            err_buf,
            sizeof(err_buf)
        );
        assert(rc == 0);
        printf(
            "Batch evaluation rc=%d verdict=%d admitted=%u quarantined=%u\n",
            rc,
            verdict,
            admitted,
            quarantined
        );

        /* Test refresh with same snapshot */
        int ref_rc = aegis_refresh(eng, snapshot_path, err_buf, sizeof(err_buf));
        assert(ref_rc == 0);
        printf("Engine refresh rc=%d\n", ref_rc);

        aegis_close(eng);
        printf("Engine closed successfully\n");
        free(policy_json);
    } else {
        printf("No snapshot path provided; basic C ABI interface verified successfully.\n");
    }

    return 0;
}
