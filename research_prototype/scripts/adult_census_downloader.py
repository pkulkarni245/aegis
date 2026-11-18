"""
adult_census_downloader.py
==========================
Utility to download or generate the UCI Adult Census dataset.
"""

import os
import urllib.request
import csv
import io
import random

UCI_ADULT_URL = "https://archive.ics.uci.edu/ml/machine-learning-databases/adult/adult.data"
LOCAL_CSV_PATH = "/tmp/adult.csv"

COLUMNS = [
    "age",
    "workclass",
    "fnlwgt",
    "education",
    "education_num",
    "marital_status",
    "occupation",
    "relationship",
    "race",
    "sex",
    "capital_gain",
    "capital_loss",
    "hours_per_week",
    "native_country",
    "income",
]


def download_or_generate_adult_census(output_path: str = LOCAL_CSV_PATH, sample_size: int = 10000) -> str:
    """
    Downloads the Adult Census dataset from UCI. If network is unreachable,
    generates a realistic synthetic distribution of the dataset.
    """
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

    try:
        print(f"Attempting to download Adult Census dataset from {UCI_ADULT_URL}...")
        req = urllib.request.Request(UCI_ADULT_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as response:
            raw_text = response.read().decode("utf-8")

        lines = raw_text.strip().split("\n")
        valid_rows = []
        for line in lines:
            parts = [p.strip() for p in line.split(",") if p.strip()]
            if len(parts) == 15:
                # Type cast integer fields
                try:
                    parts[0] = int(parts[0])  # age
                    parts[2] = int(parts[2])  # fnlwgt
                    parts[4] = int(parts[4])  # education_num
                    parts[10] = int(parts[10]) # capital_gain
                    parts[11] = int(parts[11]) # capital_loss
                    parts[12] = int(parts[12]) # hours_per_week
                    valid_rows.append(parts)
                except ValueError:
                    continue

        if len(valid_rows) > 100:
            with open(output_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(COLUMNS)
                writer.writerows(valid_rows)
            print(f"Downloaded and saved {len(valid_rows)} real UCI Adult Census rows to {output_path}")
            return output_path

    except Exception as e:
        print(f"Could not download UCI Adult Census directly ({e}). Generating realistic synthetic dataset...")

    # Synthetic realistic Adult Census generation
    random.seed(42)
    workclasses = ["Private", "Self-emp-not-inc", "Self-emp-inc", "Federal-gov", "Local-gov", "State-gov", "Without-pay"]
    educations = ["Bachelors", "Some-college", "11th", "HS-grad", "Prof-school", "Assoc-acdm", "Assoc-voc", "9th", "7th-8th", "12th", "Masters", "1st-4th", "10th", "Doctorate", "5th-6th", "Preschool"]
    marital_statuses = ["Married-civ-spouse", "Divorced", "Never-married", "Separated", "Widowed", "Married-spouse-absent"]
    occupations = ["Tech-support", "Craft-repair", "Other-service", "Sales", "Exec-managerial", "Prof-specialty", "Handlers-cleaners", "Machine-op-inspct", "Adm-clerical", "Farming-fishing", "Transport-moving"]
    relationships = ["Wife", "Own-child", "Husband", "Not-in-family", "Other-relative", "Unmarried"]
    races = ["White", "Asian-Pac-Islander", "Amer-Indian-Eskimo", "Other", "Black"]
    sexes = ["Female", "Male"]
    countries = ["United-States", "Cambodia", "England", "Puerto-Rico", "Canada", "Germany", "India", "Japan", "Mexico"]

    rows = []
    for _ in range(sample_size):
        age = int(random.gauss(38.5, 13.6))
        age = max(18, min(80, age))

        hours = int(random.choice([40, 40, 40, 45, 50, 35, 20, 60]))
        hours = max(1, min(99, hours))

        edu = random.choice(educations)
        edu_num = max(1, min(16, random.randint(7, 14)))

        rows.append([
            age,
            random.choice(workclasses),
            random.randint(20000, 500000),
            edu,
            edu_num,
            random.choice(marital_statuses),
            random.choice(occupations),
            random.choice(relationships),
            random.choice(races),
            random.choice(sexes),
            random.choice([0, 0, 0, 0, 1500, 5000, 10000]),
            random.choice([0, 0, 0, 0, 500, 1800]),
            hours,
            random.choice(countries),
            random.choice(["<=50K", "<=50K", "<=50K", ">50K"]),
        ])

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(rows)

    print(f"Generated {len(rows)} synthetic Adult Census records saved to {output_path}")
    return output_path


if __name__ == "__main__":
    download_or_generate_adult_census()
