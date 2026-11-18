import os
import urllib.request
import zipfile
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

UCI_DIABETES_URL = "https://archive.ics.uci.edu/static/public/296/diabetes+130-us+hospitals+for+years+1999-2008.zip"
CACHE_DIR = "/tmp/uci_diabetes"
PARQUET_OUTPUT = "/tmp/real_uci_diabetes_100k.parquet"

def get_or_download_uci_diabetes(output_path: str = PARQUET_OUTPUT) -> pa.Table:
    # checks if parquet already exists, else downloads real dataset from uci repo
    if os.path.exists(output_path):
        print(f"Loading cached real UCI Diabetes dataset from {output_path}...")
        return pq.read_table(output_path)

    os.makedirs(CACHE_DIR, exist_ok=True)
    zip_path = os.path.join(CACHE_DIR, "dataset.zip")
    csv_path = os.path.join(CACHE_DIR, "diabetic_data.csv")

    if not os.path.exists(csv_path):
        print(f"Downloading real UCI Diabetes 130-US Hospitals dataset (101,766 rows x 50 cols) from {UCI_DIABETES_URL}...")
        req = urllib.request.Request(UCI_DIABETES_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(zip_path, "wb") as f:
            f.write(resp.read())

        print("Extracting ZIP archive...")
        with zipfile.ZipFile(zip_path, "r") as z:
            z.extractall(CACHE_DIR)

    print("Reading and cleaning diabetic_data.csv...")
    df = pd.read_csv(csv_path)

    # clean '?' missing indicator strings to empty or unknown
    df = df.replace("?", "Unknown")

    # apply standard domain generalization hierarchy (DGH)
    # 1. ICD-9 disease categories (first 3 digits)
    for c in ["diag_1", "diag_2", "diag_3"]:
        df[c + "_chapter"] = df[c].apply(lambda x: str(x).split(".")[0].strip())

    # 2. Length of stay generalization
    def bin_stay(days):
        try:
            d = int(days)
            if d <= 3: return "1-3_days"
            if d <= 7: return "4-7_days"
            return "8+_days"
        except (ValueError, TypeError):
            return "Unknown"
    df["time_in_hospital_binned"] = df["time_in_hospital"].apply(bin_stay)

    # 3. Lab procedures generalization
    def bin_labs(n):
        try:
            val = int(n)
            if val <= 30: return "Labs_Low"
            if val <= 60: return "Labs_Med"
            return "Labs_High"
        except (ValueError, TypeError):
            return "Unknown"
    df["num_lab_procedures_binned"] = df["num_lab_procedures"].apply(bin_labs)

    # 4. Medication counts generalization
    def bin_meds(n):
        try:
            val = int(n)
            if val <= 10: return "Meds_Low"
            if val <= 20: return "Meds_Med"
            return "Meds_High"
        except (ValueError, TypeError):
            return "Unknown"
    df["num_medications_binned"] = df["num_medications"].apply(bin_meds)

    # convert numeric types
    int_cols = [
        "time_in_hospital", "num_lab_procedures", "num_procedures",
        "num_medications", "number_outpatient", "number_emergency",
        "number_inpatient", "number_diagnoses"
    ]
    for c in int_cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)

    table = pa.Table.from_pandas(df)
    pq.write_table(table, output_path, compression="snappy")
    print(f"Saved real UCI Diabetes dataset to {output_path} ({len(table):,} rows, {len(table.column_names)} cols).")
    return table

if __name__ == "__main__":
    get_or_download_uci_diabetes()
