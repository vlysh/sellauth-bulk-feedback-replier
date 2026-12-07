# SellAuth Bulk Feedback Replier

A Python utility for retrieving SellAuth feedback and posting replies in bulk. It is designed to help shop owners respond to unreplied feedback without manually opening each review.

## Features

- Retrieves feedback using the SellAuth API and handles paginated results.
- Targets feedback that does not already have a reply.
- Supports a dry-run mode before any replies are sent.
- Adds a configurable delay between reply requests.
- Tracks progress in a local SQLite database so completed items are skipped on subsequent runs.
- Retries temporary request failures and records errors.
- Writes activity to a local log file.
- Loads API credentials and the shop ID from environment variables.

## Requirements

- Python 3.10 or newer
- A SellAuth API key with permission to read feedback and post replies

## Installation

1. Clone or download this repository.
2. Install the dependencies:

   ```bash
   python -m pip install -r requirements.txt
   ```

3. Create a `.env` file by copying `.env.example`.
4. Add your own API key and shop ID to `.env`:

   ```dotenv
   SELLAUTH_API_KEY=your_api_key_here
   SELLAUTH_SHOP_ID=your_shop_id_here
   ```

   Keep `.env` private. Do not commit API keys, tokens, or other credentials to source control.

## Usage

### Dry run (recommended first step)

Run the script without `--send` to retrieve feedback and populate the local queue. No replies are posted in this mode.

```bash
python main.py
```

### Post replies

When the dry-run results look correct, start live mode:

```bash
python main.py --send
```

The script asks you to type `SEND` before posting replies. The default delay between requests is two seconds.

### Resume an interrupted run

Run the same live command again:

```bash
python main.py --send
```

Feedback already marked as replied in the local database is skipped. Failed items remain available for another attempt. Keep the local `progress.sqlite3` file if you want to preserve progress between runs.

## Command-line options

| Command | Description |
| --- | --- |
| `python main.py` | Scan feedback and show a dry-run summary. |
| `python main.py --send` | Post replies after interactive confirmation. |
| `python main.py --status` | Show locally stored progress without calling the API. |
| `python main.py --rescan` | Fetch feedback again and add newly found unreplied items. |
| `python main.py --send --limit 25` | Post at most 25 replies in this run. |
| `python main.py --send --delay 3` | Use a three-second delay between reply requests. |

## Customizing the reply

Edit the `REPLY_TEXT` value near the top of `main.py` to change the message sent to customers. Review the wording before running live mode.

## Local files

The following files are created locally while the script runs:

- `progress.sqlite3` - feedback IDs and processing status
- `replier.log` - execution and error log
- `.env` - your local API configuration

These files are excluded by `.gitignore`. Do not publish your database, logs, or `.env` file.

## API endpoints

The utility uses these SellAuth API endpoints:

- `GET /v1/shops/{shopId}/feedbacks` - retrieve feedback
- `POST /v1/shops/{shopId}/feedbacks/{feedbackId}/reply` - reply to a feedback item

Refer to the [SellAuth API documentation](https://sellauth.mintlify.site/api-reference/feedbacks/reply-to-feedback) for current endpoint details and requirements.
