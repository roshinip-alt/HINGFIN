
import os
import re
import asyncio
import hashlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.errors import FloodWaitError

load_dotenv()

API_ID = int(os.getenv("TELEGRAM_API_ID"))
API_HASH = os.getenv("TELEGRAM_API_HASH")
SALT = os.getenv("HINGFIN_AUTHOR_SALT")

if not SALT:
    raise ValueError("Missing author hashing salt")

# Add all your group usernames here
GROUPS = [
    "stockmarketaddadiscussions",

]

LIMIT = 1000

OUTPUT_DIR = "../../Dataset/telegram"
CSV_FILE = os.path.join(OUTPUT_DIR, "telegram_raw.csv")
PARQUET_FILE = os.path.join(OUTPUT_DIR, "telegram_raw.parquet")

client = TelegramClient(
    "telegram_session",
    API_ID,
    API_HASH
)


def clean_pii(text):

    text = re.sub(
        r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b',
        '<EMAIL>', text
    )

    text = re.sub(r'\b\d{12}\b', '<ID>', text)

    text = re.sub(
        r'(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)',
        '<PHONE>', text
    )

    return text


def hash_author(sender_id):

    if sender_id is None:
        return None

    value = str(sender_id) + SALT

    return hashlib.sha256(
        value.encode()
    ).hexdigest()


def create_record(message, source_name,
                  source_id, username):

    if not message.message:
        return None

    created_utc = message.date.astimezone(
        timezone.utc
    )

    created_ist = created_utc.astimezone(
        ZoneInfo("Asia/Kolkata")
    )

    return {
        "post_id": f"TG_{source_id}_{message.id}",
        "source": source_name,
        "platform_id": message.id,
        "text_raw": clean_pii(message.message),
        "created_utc": created_utc.isoformat(),
        "created_ist": created_ist.isoformat(),
        "author_hash": hash_author(message.sender_id),
        "parent_id": None,
        "url": (
            f"https://t.me/{username}/{message.id}"
            if username else None
        ),
        "collection_date": datetime.now(
            timezone.utc
        ).date().isoformat()
    }


async def scrape_group(username):

    records = []

    print(f"\nScraping: {username}")

    entity = await client.get_entity(username)

    # This function is for member-to-member groups.
    if not entity.megagroup:
        print(
            f"Skipping {username}: "
            "not a discussion group."
        )
        return records

    print("Group:", entity.title)
    print("Group ID:", entity.id)

    async for message in client.iter_messages(
        entity,
        limit=LIMIT
    ):

        if message.action:
            continue

        record = create_record(
            message,
            entity.title,
            entity.id,
            username
        )

        if record:
            records.append(record)

    print(f"Messages collected: {len(records)}")

    return records


def save_records(new_records):

    os.makedirs(OUTPUT_DIR, exist_ok=True)

    if not new_records:
        print("No new messages collected.")
        return

    new_df = pd.DataFrame(new_records)

    if os.path.exists(CSV_FILE):

        old_df = pd.read_csv(CSV_FILE)

        combined_df = pd.concat(
            [old_df, new_df],
            ignore_index=True
        )

    else:
        combined_df = new_df

    # Prevent repeated messages
    combined_df.drop_duplicates(
        subset=["post_id"],
        keep="first",
        inplace=True
    )

    combined_df.to_csv(
        CSV_FILE,
        index=False
    )

    combined_df.to_parquet(
        PARQUET_FILE,
        index=False
    )

    print("\nDATASET SAVED")
    print("Total unique messages:", len(combined_df))


async def main():

    await client.start()

    all_records = []

    for username in GROUPS:

        try:

            records = await scrape_group(username)

            all_records.extend(records)

        except FloodWaitError as error:

            print(
                f"Rate limit reached. "
                f"Waiting {error.seconds} seconds."
            )

            await asyncio.sleep(error.seconds)

        except Exception as error:

            print(f"Error scraping {username}: {error}")

    save_records(all_records)

    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
