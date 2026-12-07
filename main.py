import argparse
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_URL = "https://api.sellauth.com/v1"
DEFAULT_DELAY = 2.0
PAGE_SIZE = 100
REPLY_TEXT = (
    "Thank you so much for your feedback! ❤️ We truly appreciate your support "
    "and are glad you had a great experience with us. Looking forward to serving you again!"
)

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "progress.sqlite3"
LOG_PATH = ROOT / "replier.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("sellauth-replier")


def db_connect():
    con = sqlite3.connect(DB_PATH)
    con.execute("""
        CREATE TABLE IF NOT EXISTS feedback_queue (
            feedback_id INTEGER PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    con.commit()
    return con


def api_session():
    load_dotenv(ROOT / ".env")
    token = os.getenv("SELLAUTH_API_KEY", "").strip()
    shop_id = os.getenv("SELLAUTH_SHOP_ID", "").strip()
    if not token:
        raise SystemExit(
            "Missing SELLAUTH_API_KEY. Add it to the .env file. "
            "Do not paste your API key into main.py."
        )
    if not shop_id:
        raise SystemExit("Missing SELLAUTH_SHOP_ID. Add your shop ID to the .env file.")
    global SHOP_ID
    SHOP_ID = shop_id
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "SellAuth-Bulk-Feedback-Replier/1.0",
    })
    return session


def request_json(session, method, url, *, json=None, params=None, retries=5):
    for attempt in range(retries):
        try:
            response = session.request(
                method, url, json=json, params=params, timeout=30
            )
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After")
                wait = float(retry_after) if retry_after else min(5 * (attempt + 1), 60)
                log.warning("Rate limited (429). Waiting %.1f seconds.", wait)
                time.sleep(wait)
                continue
            if response.status_code in (500, 502, 503, 504):
                wait = min(3 * (attempt + 1), 30)
                log.warning("SellAuth server error %s. Retrying in %ss.",
                            response.status_code, wait)
                time.sleep(wait)
                continue
            response.raise_for_status()
            if not response.content:
                return {}
            try:
                return response.json()
            except ValueError:
                raise RuntimeError(
                    f"Expected JSON from SellAuth, got: {response.text[:500]}"
                )
        except requests.RequestException as exc:
            if attempt == retries - 1:
                raise
            wait = min(3 * (attempt + 1), 30)
            log.warning("Request failed: %s. Retrying in %ss.", exc, wait)
            time.sleep(wait)
    raise RuntimeError("Request failed after retry attempts.")


def extract_page(payload):
    """Handle the documented Laravel-style {data, current_page, last_page, total} response."""
    if not isinstance(payload, dict):
        raise RuntimeError("Unexpected feedback response: expected a JSON object.")
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise RuntimeError(
            "Could not find a 'data' list in the feedback response. "
            f"Response keys: {list(payload.keys())}"
        )
    return rows, int(payload.get("current_page") or payload.get("page") or 1), int(
        payload.get("last_page") or 1
    )


def is_unreplied(item):
    # The documented response exposes the reply field; null/empty means unreplied.
    return item.get("reply") is None or (
        isinstance(item.get("reply"), str) and not item["reply"].strip()
    )


def scan_feedbacks(session, con, refresh=False):
    url = f"{BASE_URL}/shops/{SHOP_ID}/feedbacks"
    page = 1
    total_seen = 0
    added = 0

    log.info("Scanning feedbacks for shop %s...", SHOP_ID)
    while True:
        # SellAuth's reference documents these fields in the GET request body.
        payload = {
            "page": page,
            "perPage": PAGE_SIZE,
            "has_reply": False,
        }
        result = request_json(session, "GET", url, json=payload)
        rows, current_page, last_page = extract_page(result)

        if not rows:
            break

        total_seen += len(rows)
        for item in rows:
            if not isinstance(item, dict) or item.get("id") is None:
                continue
            # Enforce the scope locally too, even when the server-side filter is applied.
            if not is_unreplied(item):
                continue
            feedback_id = int(item["id"])
            cur = con.execute(
                """INSERT OR IGNORE INTO feedback_queue(feedback_id, status)
                   VALUES (?, 'pending')""",
                (feedback_id,),
            )
            added += cur.rowcount

        con.commit()
        log.info(
            "Fetched page %s/%s (%s records); %s new unreplied feedbacks queued.",
            current_page, last_page, len(rows), added
        )
        if current_page >= last_page or len(rows) == 0:
            break
        page = current_page + 1

    pending = con.execute(
        "SELECT COUNT(*) FROM feedback_queue WHERE status IN ('pending', 'failed')"
    ).fetchone()[0]
    log.info("Scan complete. Records fetched: %s | New queued: %s | Pending/failed: %s",
             total_seen, added, pending)
    return pending


def send_replies(session, con, delay, limit=None):
    rows = con.execute(
        """SELECT feedback_id FROM feedback_queue
           WHERE status IN ('pending', 'failed')
           ORDER BY feedback_id ASC"""
    ).fetchall()

    if limit is not None:
        rows = rows[:limit]

    if not rows:
        log.info("No pending feedbacks. Nothing to send.")
        return

    log.warning("LIVE MODE: about to post replies to %s feedbacks.", len(rows))
    posted = 0
    failed = 0
    url_template = f"{BASE_URL}/shops/{SHOP_ID}/feedbacks/{{}}/reply"

    for index, (feedback_id,) in enumerate(rows, start=1):
        try:
            result = request_json(
                session,
                "POST",
                url_template.format(feedback_id),
                json={"reply": REPLY_TEXT},
            )
            con.execute(
                """UPDATE feedback_queue
                   SET status='replied', attempts=attempts+1,
                       last_error=NULL, updated_at=CURRENT_TIMESTAMP
                   WHERE feedback_id=?""",
                (feedback_id,),
            )
            con.commit()
            posted += 1
            log.info("[%s/%s] Replied to feedback ID %s", index, len(rows), feedback_id)
        except Exception as exc:
            con.execute(
                """UPDATE feedback_queue
                   SET status='failed', attempts=attempts+1,
                       last_error=?, updated_at=CURRENT_TIMESTAMP
                   WHERE feedback_id=?""",
                (str(exc)[:1000], feedback_id),
            )
            con.commit()
            failed += 1
            log.exception("[%s/%s] Failed feedback ID %s", index, len(rows), feedback_id)

        if index < len(rows):
            time.sleep(delay)

    log.info("Run finished. Successful: %s | Failed: %s", posted, failed)


def show_status(con):
    rows = con.execute(
        "SELECT status, COUNT(*) FROM feedback_queue GROUP BY status ORDER BY status"
    ).fetchall()
    print("\nProgress database:")
    if not rows:
        print("  No feedbacks scanned yet.")
    for status, count in rows:
        print(f"  {status}: {count}")
    print(f"\nDatabase: {DB_PATH}")
    print(f"Log:      {LOG_PATH}")


def main():
    parser = argparse.ArgumentParser(
        description="Safely bulk-reply to unreplied SellAuth feedback."
    )
    parser.add_argument(
        "--send", action="store_true",
        help="Actually post replies. Without this flag, the script only scans/dry-runs."
    )
    parser.add_argument(
        "--delay", type=float, default=DEFAULT_DELAY,
        help="Seconds between reply requests (default: 2)."
    )
    parser.add_argument(
        "--limit", type=int, default=None,
        help="Optional maximum number of replies in this run."
    )
    parser.add_argument(
        "--status", action="store_true",
        help="Show local progress without making API calls."
    )
    parser.add_argument(
        "--rescan", action="store_true",
        help="Scan the API again and add newly found unreplied feedbacks."
    )
    args = parser.parse_args()

    if args.delay < 0:
        parser.error("--delay cannot be negative.")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1.")

    con = db_connect()
    try:
        if args.status:
            show_status(con)
            return

        session = api_session()

        # First run and explicit --rescan both refresh the local queue.
        if args.rescan or con.execute(
            "SELECT COUNT(*) FROM feedback_queue"
        ).fetchone()[0] == 0:
            scan_feedbacks(session, con)

        if not args.send:
            print("\nDRY RUN ONLY: no replies were posted.")
            show_status(con)
            print("\nReview the counts, then run: python main.py --send")
            return

        print(
            "\nYou are about to post the configured thank-you reply to "
            "unreplied feedback for the configured SellAuth shop."
        )
        confirmation = input("Type SEND to continue: ").strip()
        if confirmation != "SEND":
            print("Cancelled. No replies were posted.")
            return

        send_replies(session, con, args.delay, args.limit)
        show_status(con)
    finally:
        con.close()


if __name__ == "__main__":
    main()

# ============================================================================
#
#                         MADE BY VLYSH
#
# ============================================================================
