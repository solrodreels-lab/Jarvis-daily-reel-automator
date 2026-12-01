"""
One-time YouTube authorization helper.
"""
import json
from pathlib import Path
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

def main() -> None:
    creds_file = Path("credentials.json")
    if not creds_file.exists():
        raise SystemExit("credentials.json not found.")

    flow = InstalledAppFlow.from_client_secrets_file(str(creds_file), SCOPES)
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")

    token_json = creds.to_json()
    Path("token.json").write_text(token_json, encoding="utf-8")

    print("\n--- copy these into GitHub secrets ---")
    print(f"YT_CLIENT_ID     = {json.loads(token_json)['client_id']}")
    print(f"YT_CLIENT_SECRET = {json.loads(token_json)['client_secret']}")
    print(f"YT_REFRESH_TOKEN = {creds.refresh_token}")
    print("--------------------------------------")

if __name__ == "__main__":
    main()