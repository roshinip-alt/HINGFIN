
import re
import hashlib
import unicodedata
from pathlib import Path
from collections import defaultdict

import pandas as pd
from datasketch import MinHash, MinHashLSH


# =====================================================
# 1. PATH CONFIGURATION
# =====================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATA_DIR = PROJECT_ROOT / "Dataset" / "telegram"

INPUT_FILE = DATA_DIR / "telegram_raw.csv"

OUTPUT_CSV = DATA_DIR / "telegram_cleaned.csv"
OUTPUT_PARQUET = DATA_DIR / "telegram_cleaned.parquet"

REJECTED_FILE = DATA_DIR / "telegram_rejected.csv"
REPORT_FILE = DATA_DIR / "telegram_cleaning_report.csv"


# =====================================================
# 2. PARAMETERS
# =====================================================

MIN_LENGTH = 10
MAX_LENGTH = 600

SHINGLE_SIZE = 5

NEAR_DUPLICATE_THRESHOLD = 0.85
AUTHOR_DUPLICATE_THRESHOLD = 0.90

NUM_PERM = 128

AUTHOR_MIN_POSTS = 200
AUTHOR_DUPLICATE_RATE = 0.80


# =====================================================
# 3. LOAD DATA
# =====================================================

def load_data():

    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Input file not found: {INPUT_FILE}"
        )

    df = pd.read_csv(INPUT_FILE)

    if "text_raw" not in df.columns:
        raise ValueError("Missing text_raw column")

    if "post_id" not in df.columns:
        raise ValueError("Missing post_id column")

    print("Raw records loaded:", len(df))

    return df


# =====================================================
# 4. TEXT CLEANING
# =====================================================

def normalize_zero_width(text):

    result = []

    devanagari_range = range(0x0900, 0x0980)

    for i, char in enumerate(text):

        if char in ("\u200b",):
            continue

        if char in ("\u200c", "\u200d"):

            previous = text[i - 1] if i > 0 else ""
            following = text[i + 1] if i + 1 < len(text) else ""

            # Preserve joiners needed for Devanagari
            if (
                previous
                and following
                and ord(previous) in devanagari_range
                and ord(following) in devanagari_range
            ):
                result.append(char)

            continue

        result.append(char)

    return "".join(result)


def clean_text(text):

    if pd.isna(text):
        return ""

    text = str(text)

    # Unicode NFC normalization
    text = unicodedata.normalize("NFC", text)

    # Remove zero-width characters appropriately
    text = normalize_zero_width(text)

    # Replace URLs
    text = re.sub(
        r'https?://\S+|www\.\S+',
        '<URL>',
        text,
        flags=re.IGNORECASE
    )

    # Replace user mentions
    text = re.sub(
        r'(?<!\w)@[A-Za-z0-9_]+',
        '<USER>',
        text
    )

    text = re.sub(
        r'(?<!\w)u/[A-Za-z0-9_-]+',
        '<USER>',
        text,
        flags=re.IGNORECASE
    )

    # Standardize cashtags
    text = re.sub(
        r'\$[A-Za-z][A-Za-z0-9._-]*',
        lambda m: m.group(0).upper(),
        text
    )

    # Normalize whitespace
    text = re.sub(r'\s+', ' ', text).strip()

    return text


# =====================================================
# 5. LENGTH FILTER
# =====================================================

def apply_length_filter(df):

    lengths = df["text_clean"].str.len()

    invalid = (
        (lengths < MIN_LENGTH)
        | (lengths > MAX_LENGTH)
    )

    rejected = df[invalid].copy()
    rejected["rejection_reason"] = "invalid_length"

    remaining = df[~invalid].copy()

    print("Removed by length filter:", len(rejected))

    return remaining, rejected


# =====================================================
# 6. PROMOTIONAL / SPAM FILTER
# =====================================================

PROMO_PATTERNS = [
    r'join\s+my\s+channel',
    r'telegram\s+link',
    r'dm\s+for\s+tips',
    r'calls\s+deta\s+hu',
    r'sure\s+shot\s+tip'
]

PROMO_REGEX = re.compile(
    "|".join(PROMO_PATTERNS),
    flags=re.IGNORECASE
)

PHONE_REGEX = re.compile(
    r'<PHONE>',
    flags=re.IGNORECASE
)

ALL_CAPS_REGEX = re.compile(
    r'(?<![A-Za-z])[A-Z][A-Z0-9\s!?,.:;()\-]{30,}(?![a-z])'
)


def is_promotional(text):

    if PROMO_REGEX.search(text):
        return True

    if PHONE_REGEX.search(text):
        return True

    # Detect uninterrupted uppercase stretches
    for match in ALL_CAPS_REGEX.finditer(text):

        if sum(c.isalpha() for c in match.group()) > 30:
            return True

    return False


def apply_promo_filter(df):

    mask = df["text_clean"].apply(is_promotional)

    rejected = df[mask].copy()
    rejected["rejection_reason"] = "promotional_or_spam"

    remaining = df[~mask].copy()

    print("Removed as promotional/spam:", len(rejected))

    return remaining, rejected


# =====================================================
# 7. CHARACTER SHINGLES
# =====================================================

def get_shingles(text):

    text = text.lower()

    if len(text) < SHINGLE_SIZE:
        return {text}

    return {
        text[i:i + SHINGLE_SIZE]
        for i in range(len(text) - SHINGLE_SIZE + 1)
    }


def calculate_jaccard(set_a, set_b):

    union = set_a | set_b

    if not union:
        return 1.0

    return len(set_a & set_b) / len(union)


def create_minhash(shingles):

    mh = MinHash(num_perm=NUM_PERM)

    for shingle in shingles:
        mh.update(shingle.encode("utf-8"))

    return mh


# =====================================================
# 8. DUPLICATE-AUTHOR RATE FILTER
# =====================================================

def remove_duplicate_authors(df):

    if "author_hash" not in df.columns:
        print("No author_hash column. Skipping author filter.")
        return df, df.iloc[0:0].copy()

    df = df.copy()

    # Only authors with more than 200 posts
    author_counts = df["author_hash"].value_counts()

    suspicious_authors = author_counts[
        author_counts > AUTHOR_MIN_POSTS
    ].index

    flagged_authors = []

    for author in suspicious_authors:

        author_df = df[
            df["author_hash"] == author
        ]

        lsh = MinHashLSH(
            threshold=AUTHOR_DUPLICATE_THRESHOLD,
            num_perm=NUM_PERM
        )

        shingles_by_id = {}
        minhashes_by_id = {}

        duplicated_ids = set()

        for index, row in author_df.iterrows():

            text = row["text_clean"]
            shingles = get_shingles(text)

            mh = create_minhash(shingles)

            candidates = lsh.query(mh)

            for candidate in candidates:

                other_shingles = shingles_by_id[candidate]

                similarity = calculate_jaccard(
                    shingles,
                    other_shingles
                )

                if similarity > AUTHOR_DUPLICATE_THRESHOLD:

                    duplicated_ids.add(index)
                    duplicated_ids.add(int(candidate))

            lsh.insert(str(index), mh)

            shingles_by_id[str(index)] = shingles

        duplicate_rate = (
            len(duplicated_ids) / len(author_df)
        )

        print(
            f"Author {author}: "
            f"{duplicate_rate:.2%} duplicate-related posts"
        )

        if duplicate_rate > AUTHOR_DUPLICATE_RATE:
            flagged_authors.append(author)

    rejected = df[
        df["author_hash"].isin(flagged_authors)
    ].copy()

    rejected["rejection_reason"] = "duplicate_author"

    remaining = df[
        ~df["author_hash"].isin(flagged_authors)
    ].copy()

    print("Suspicious authors removed:", len(flagged_authors))
    print("Posts removed:", len(rejected))

    return remaining, rejected


# =====================================================
# 9. EXACT DEDUPLICATION
# =====================================================

def exact_deduplication(df):

    df = df.copy()

    df["_timestamp"] = pd.to_datetime(
        df["created_utc"],
        errors="coerce",
        utc=True
    )

    df.sort_values(
        "_timestamp",
        na_position="last",
        inplace=True
    )

    duplicated = df.duplicated(
        subset=["text_clean"],
        keep="first"
    )

    rejected = df[duplicated].copy()
    rejected["rejection_reason"] = "exact_duplicate"

    remaining = df[~duplicated].copy()

    remaining.drop(columns=["_timestamp"], inplace=True)
    rejected.drop(columns=["_timestamp"], inplace=True)

    print("Exact duplicates removed:", len(rejected))

    return remaining, rejected


# =====================================================
# 10. NEAR-DUPLICATE REMOVAL USING MINHASH LSH
# =====================================================

def near_deduplication(df):

    df = df.copy()

    df["_timestamp"] = pd.to_datetime(
        df["created_utc"],
        errors="coerce",
        utc=True
    )

    df.sort_values(
        "_timestamp",
        na_position="last",
        inplace=True
    )

    lsh = MinHashLSH(
        threshold=NEAR_DUPLICATE_THRESHOLD,
        num_perm=NUM_PERM
    )

    kept_indices = []
    rejected_indices = []

    shingles_by_id = {}

    for index, row in df.iterrows():

        text = row["text_clean"]

        shingles = get_shingles(text)

        mh = create_minhash(shingles)

        candidates = lsh.query(mh)

        is_duplicate = False

        for candidate in candidates:

            other_shingles = shingles_by_id[candidate]

            similarity = calculate_jaccard(
                shingles,
                other_shingles
            )

            if similarity >= NEAR_DUPLICATE_THRESHOLD:
                is_duplicate = True
                break

        if is_duplicate:

            rejected_indices.append(index)

        else:

            kept_indices.append(index)

            lsh.insert(str(index), mh)

            shingles_by_id[str(index)] = shingles

    remaining = df.loc[kept_indices].copy()
    rejected = df.loc[rejected_indices].copy()

    remaining.drop(columns=["_timestamp"], inplace=True)
    rejected.drop(columns=["_timestamp"], inplace=True)

    rejected["rejection_reason"] = "near_duplicate"

    print("Near duplicates removed:", len(rejected))

    return remaining, rejected


# =====================================================
# 11. MAIN PIPELINE
# =====================================================

def main():

    df = load_data()

    initial_count = len(df)

    # Step 1: Clean text
    df["text_clean"] = df["text_raw"].apply(clean_text)

    print("\nText cleaning completed.")

    all_rejected = []

    # Step 2: Length filtering
    df, rejected = apply_length_filter(df)
    all_rejected.append(rejected)

    # Step 3: Promotional filtering
    df, rejected = apply_promo_filter(df)
    all_rejected.append(rejected)

    # Step 4: Duplicate-author filtering
    df, rejected = remove_duplicate_authors(df)
    all_rejected.append(rejected)

    # Step 5: Exact deduplication
    df, rejected = exact_deduplication(df)
    all_rejected.append(rejected)

    # Step 6: Near-duplicate deduplication
    df, rejected = near_deduplication(df)
    all_rejected.append(rejected)

    # Save cleaned dataset
    df.to_csv(OUTPUT_CSV, index=False)

    df.to_parquet(
        OUTPUT_PARQUET,
        index=False
    )

    # Save rejected records
    rejected_df = pd.concat(
        all_rejected,
        ignore_index=True
    )

    rejected_df.to_csv(
        REJECTED_FILE,
        index=False
    )

    # Save cleaning report
    report = pd.DataFrame([
        {
            "stage": "Raw dataset",
            "records_remaining": initial_count,
            "records_removed": 0
        },
        {
            "stage": "Length filtering",
            "records_remaining": len(df) + sum(
                len(x) for x in all_rejected[1:]
            ),
            "records_removed": len(all_rejected[0])
        },
        {
            "stage": "Promotional filtering",
            "records_remaining": None,
            "records_removed": len(all_rejected[1])
        },
        {
            "stage": "Duplicate-author filtering",
            "records_remaining": None,
            "records_removed": len(all_rejected[2])
        },
        {
            "stage": "Exact deduplication",
            "records_remaining": None,
            "records_removed": len(all_rejected[3])
        },
        {
            "stage": "Near-duplicate deduplication",
            "records_remaining": len(df),
            "records_removed": len(all_rejected[4])
        }
    ])

    # Derive stage-wise remaining counts correctly
    removed_counts = [len(x) for x in all_rejected]

    remaining_count = initial_count

    report_rows = [{
        "stage": "Raw dataset",
        "records_remaining": initial_count,
        "records_removed": 0
    }]

    stage_names = [
        "Length filtering",
        "Promotional filtering",
        "Duplicate-author filtering",
        "Exact deduplication",
        "Near-duplicate deduplication"
    ]

    for name, removed in zip(stage_names, removed_counts):

        remaining_count -= removed

        report_rows.append({
            "stage": name,
            "records_remaining": remaining_count,
            "records_removed": removed
        })

    report = pd.DataFrame(report_rows)

    report.to_csv(REPORT_FILE, index=False)

    print("\n" + "=" * 45)
    print("CLEANING COMPLETED")
    print("=" * 45)

    print("Original records:", initial_count)
    print("Final records:", len(df))
    print("Total removed:", initial_count - len(df))

    print("\nOutput files:")
    print(OUTPUT_CSV)
    print(OUTPUT_PARQUET)
    print(REJECTED_FILE)
    print(REPORT_FILE)


if __name__ == "__main__":
    main()
