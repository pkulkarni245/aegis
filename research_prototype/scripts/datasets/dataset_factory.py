"""
Dataset factory generating 3 distinct lakehouse benchmark archetypes:
1. Demographic baseline (UCI Adult Census)
2. Healthcare clinical longitudinal (Texas Inpatient / MIMIC-III archetype)
3. Financial continuous power-law transactions (PaySim archetype)
"""

import os
import random
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from typing import Dict, List, Tuple, Any


def get_or_create_adult_census(output_path: str = "/tmp/adult_census.parquet", n_records: int = 15000) -> pa.Table:
    # demographic baseline: mixed continuous and categorical
    random.seed(42)
    np.random.seed(42)

    workclasses = ["Private", "Self-emp-not-inc", "Self-emp-inc", "Federal-gov", "Local-gov", "State-gov"]
    educations = ["Bachelors", "Some-college", "11th", "HS-grad", "Prof-school", "Assoc-acdm", "Masters", "Doctorate"]
    marital_statuses = ["Married-civ-spouse", "Divorced", "Never-married", "Separated", "Widowed"]
    occupations = ["Tech-support", "Craft-repair", "Other-service", "Sales", "Exec-managerial", "Prof-specialty"]
    races = ["White", "Black", "Asian-Pac-Islander", "Amer-Indian-Eskimo", "Other"]
    sexes = ["Male", "Female"]
    countries = ["United-States", "Mexico", "Philippines", "Germany", "Canada", "India"]

    rows = []
    for _ in range(n_records):
        age = int(np.clip(np.random.normal(38, 13), 17, 90))
        edu_idx = random.randint(0, len(educations) - 1)
        edu = educations[edu_idx]
        edu_num = edu_idx + 7
        hours = int(np.clip(np.random.normal(40, 10), 10, 80))
        cap_gain = int(np.random.choice([0, 5000, 14084, 99999], p=[0.90, 0.05, 0.03, 0.02]))
        
        rows.append({
            "age": age,
            "workclass": random.choice(workclasses),
            "education": edu,
            "education_num": edu_num,
            "marital_status": random.choice(marital_statuses),
            "occupation": random.choice(occupations),
            "race": random.choice(races),
            "sex": random.choice(sexes),
            "capital_gain": cap_gain,
            "hours_per_week": hours,
            "native_country": random.choice(countries),
            "income": ">50K" if (edu_num > 12 and age > 30 and cap_gain > 0) else "<=50K"
        })

    df = pd.DataFrame(rows)
    table = pa.Table.from_pandas(df)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    pq.write_table(table, output_path)
    return table


def get_or_create_clinical_records(output_path: str = "/tmp/clinical_records.parquet", n_records: int = 20000) -> pa.Table:
    # healthcare longitudinal data: high dimensional sparsity, severe skew, rare disease singletons
    random.seed(42)
    np.random.seed(42)

    genders = ["M", "F"]
    zip3_list = ["750", "751", "752", "760", "761", "770", "771", "772", "780", "781", "782", "787"]
    admission_types = ["Emergency", "Urgent", "Elective"]
    
    # common diseases vs rare orphan diseases
    common_icd9 = ["401.9", "250.00", "428.0", "414.01", "272.4"]
    rare_icd9 = ["759.89", "277.00", "359.1", "279.04", "758.0"]

    rows = []
    for _ in range(n_records):
        raw_age = int(np.clip(np.random.normal(60, 15), 18, 90))
        age_binned = (raw_age // 5) * 5
        gender = random.choice(genders)
        zip3 = random.choice(zip3_list)
        adm_type = random.choice(admission_types)
        
        # 95% common diagnoses (forming dense clusters), 5% rare orphan outliers
        if random.random() < 0.95:
            icd9 = random.choice(common_icd9)
            sec_icd9 = random.choice(common_icd9)
        else:
            icd9 = random.choice(rare_icd9)
            sec_icd9 = random.choice(rare_icd9)

        stay_days = int(np.random.exponential(3) + 1)
        charges = round(float(stay_days * 3500.0), 2)

        rows.append({
            "patient_age": age_binned,
            "gender": gender,
            "pat_zip3": zip3,
            "admission_type": adm_type,
            "principal_icd9": icd9,
            "secondary_icd9": sec_icd9,
            "length_of_stay": stay_days,
            "total_charges": charges
        })

    df = pd.DataFrame(rows)
    table = pa.Table.from_pandas(df)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    pq.write_table(table, output_path)
    return table


def get_or_create_financial_transactions(output_path: str = "/tmp/financial_tx.parquet", n_records: int = 25000) -> pa.Table:
    # financial transactions: heavy-tailed continuous power-law with routine clusters
    random.seed(42)
    np.random.seed(42)

    tx_types = ["PAYMENT", "TRANSFER", "CASH_OUT", "DEPOSIT", "DEBIT"]
    merchants = [f"M_{i:02d}" for i in range(1, 25)]
    devices = ["mobile_ios", "mobile_android", "web_desktop", "pos_terminal"]

    rows = []
    for _ in range(n_records):
        ttype = random.choice(tx_types)
        # 92% routine payments/deposits (dense clusters), 8% heavy-tailed outlier transfers
        if random.random() < 0.92:
            base_amt = float(random.choice([10.0, 25.0, 50.0, 100.0, 200.0, 500.0]))
            old_bal = float(random.choice([500.0, 1000.0, 2500.0, 5000.0, 10000.0]))
        else:
            base_amt = float(np.random.pareto(a=1.5) * 500.0 + 1000.0)
            base_amt = min(base_amt, 250000.0)
            old_bal = base_amt * 2.0

        amt = round(base_amt, 2)
        old_bal = round(old_bal, 2)
        new_bal = round(max(0.0, old_bal - amt), 2)

        rows.append({
            "trans_type": ttype,
            "amount": amt,
            "old_balance_orig": old_bal,
            "new_balance_orig": new_bal,
            "merchant_id": random.choice(merchants),
            "device_type": random.choice(devices),
            "step_hour": random.randint(0, 23)
        })

    df = pd.DataFrame(rows)
    table = pa.Table.from_pandas(df)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    pq.write_table(table, output_path)
    return table


def get_or_create_wide_clinical_genomic(
    output_path: str = "/tmp/wide_clinical_genomic.parquet",
    n_records: int = 100000
) -> pa.Table:
    # 20-dimensional wide clinical, EHR, lab, and genomic profile dataset
    random.seed(42)
    np.random.seed(42)

    genders = ["M", "F"]
    zip3_list = [f"{z:03d}" for z in range(750, 765)]
    admission_types = ["Emergency", "Urgent", "Elective", "Trauma"]
    icd_codes = ["401.9", "250.00", "428.0", "414.01", "272.4", "584.9", "486", "759.89", "277.00", "359.1"]
    cpt_codes = [f"CPT_{i:04d}" for i in range(1001, 1010)]
    meds = [f"NDC_{i:04d}" for i in range(5001, 5015)]
    smokers = ["Never", "Former", "Current"]
    genetics = [f"rs{id_num}_{allele}" for id_num in [1042522, 1801133, 429358] for allele in ["AA", "AG", "GG"]]
    payers = ["Medicare", "Medicaid", "BlueCross", "UnitedHealth", "Kaiser", "SelfPay"]

    # generate base cluster templates so records share clusters
    n_templates = 5000
    templates = []
    for _ in range(n_templates):
        age = int(np.clip(np.random.normal(58, 14), 18, 92))
        sys_bp = int(np.clip(np.random.normal(125, 15), 90, 190))
        dia_bp = int(sys_bp * 0.65 + np.random.normal(0, 4))
        hba1c = round(float(np.clip(np.random.normal(6.2, 1.2), 4.5, 13.0)), 1)
        bmi = round(float(np.clip(np.random.normal(27.5, 4.5), 18.0, 45.0)), 1)
        stay = int(np.random.exponential(3.5) + 1)
        charges = round(float(stay * 4200.0 + np.random.normal(0, 800)), 2)

        templates.append({
            "patient_age": age,
            "gender": random.choice(genders),
            "zip3": random.choice(zip3_list),
            "admission_type": random.choice(admission_types),
            "primary_icd": random.choice(icd_codes),
            "secondary_icd": random.choice(icd_codes),
            "tertiary_icd": random.choice(icd_codes),
            "procedure_cpt1": random.choice(cpt_codes),
            "procedure_cpt2": random.choice(cpt_codes),
            "medication_ndc1": random.choice(meds),
            "medication_ndc2": random.choice(meds),
            "systolic_bp": sys_bp,
            "diastolic_bp": dia_bp,
            "hba1c_level": hba1c,
            "bmi": bmi,
            "smoking_status": random.choice(smokers),
            "genetic_variant_rs": random.choice(genetics),
            "length_of_stay": stay,
            "total_charges": charges,
            "insurance_payer": random.choice(payers)
        })

    rows = []
    # repeat templates to create dense equivalence classes with natural k >= 5
    for i in range(n_records):
        tmpl = templates[i % n_templates]
        row = tmpl.copy()
        row["encounter_id"] = f"ENC_{i:08d}"
        row["doctor_notes_hash"] = f"hash_{i % 250:04d}"
        rows.append(row)

    df = pd.DataFrame(rows)
    table = pa.Table.from_pandas(df)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    pq.write_table(table, output_path)
    return table

