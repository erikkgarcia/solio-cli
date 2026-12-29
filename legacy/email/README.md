# Legacy: email delivery (not used)

Until Dec 2026 results were emailed via the Gmail API (`gmail_api.py`, OAuth token in
`credentials/token.json`) or SMTP with an app password (`email_sender.py`). Replaced by ntfy
notifications (`src/solio_cli/notify.py`): no tokens to renew.

Kept for reference only; it is not wired into `solio`. To revive it: move both files back into
`src/solio_cli/`, add `google-auth`, `google-auth-oauthlib` and `google-api-python-client`
to `pyproject.toml`, add `CREDENTIALS_DIR = PROJECT_ROOT / "credentials"` to `config.py`, set `EMAIL_ADDRESS` (+ `EMAIL_PASSWORD` for SMTP) in `.env`, run the Gmail
OAuth setup (`gmail_api.py` main), and call `send_results_email()` from `main.py`.
