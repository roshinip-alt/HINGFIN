
# -*- coding: utf-8 -*-
"""
Remove rows whose CMI bucket is "mono" from Moneycontrol
and Telegram datasets, then merge the remaining rows.

Run:
    python3 -u Scripts/remove_mono.py
"""

import os
import sys
import pandas as pd

# Project directory
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Input files
FILES = [
    os.path.join(BASE_DIR, "Dataset", "moneycontrol_cmi_3.csv"),
    os.path.join(BASE_DIR, "Dataset", "Telegram", "telegram_cmi.csv"),
]

# Output file
OUT_FILE = os.path.join(BASE_DIR, "Dataset", "no_mono_2.csv")

BUCKET_COL = "cmi_bucket"
REMOVE_LABEL = "mono"


def read_csv(path):
    if not os.path.exists(path):
        raise FileNotFoundError(f"Input CSV not found: {path}")

    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return pd.read_csv(
                path,
                encoding=enc,
                dtype=str,
                keep_default_na=False
            )
        except UnicodeDecodeError:
            continue

    raise ValueError(f"Could not decode {path}")


def find_bucket_col(df):
    if BUCKET_COL in df.columns:
        return BUCKET_COL

    for c in df.columns:
        if "bucket" in c.lower():
            return c

    sys.exit(
        f"Column '{BUCKET_COL}' not found. "
        f"Available columns: {list(df.columns)}"
    )


parts = []

for path in FILES:

    df = read_csv(path)

    col = find_bucket_col(df)

    label = df[col].astype(str).str.strip().str.lower()

    keep = df[label != REMOVE_LABEL].copy()

    keep["source_file"] = os.path.basename(path)

    print(f"\nFile: {os.path.basename(path)}")
    print(f"Total rows: {len(df)}")
    print(f"Mono rows removed: {len(df) - len(keep)}")
    print(f"Remaining rows: {len(keep)}")

    print("Bucket counts before:")
    print(df[col].value_counts().to_dict())

    print("Bucket counts after:")
    print(keep[col].value_counts().to_dict())

    parts.append(keep)


# Merge both datasets
combined = pd.concat(parts, ignore_index=True)

# Create output directory if necessary
os.makedirs(os.path.dirname(OUT_FILE), exist_ok=True)

# Save merged dataset
combined.to_csv(
    OUT_FILE,
    index=False,
    encoding="utf-8-sig"
)

print("\n--------------------------------")
print(f"Total merged rows: {len(combined)}")
print(f"Output saved to: {OUT_FILE}")
print("--------------------------------")
