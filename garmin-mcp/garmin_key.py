"""Store the Garmin Connect Personal API key in Windows Credential Manager.

Run this yourself in a terminal:
    uv run garmin_key.py            store a key (it is checked with Garmin first)
    uv run garmin_key.py --delete   remove the stored key from this computer

The key is never written to a file or printed. Create or revoke keys at
https://connect.garmin.com/app/settings/personalApiToken
"""

import getpass
import sys

import keyring
import keyring.errors
import requests
from garmin_personal_api import DEFAULT_BASE_URL, HttpError
from garmin_personal_api.constants import DEFAULT_TIMEOUT_SECONDS, TOKEN_PATH

SERVICE = "garmin-connect-personal-api"
USER = "api-key"


def stored_key() -> str | None:
    return keyring.get_password(SERVICE, USER)


def exchange(key: str) -> str:
    """Trade the key for a 24-hour access token.

    Garmin's PersonalApiAuthenticator does the same but always caches the token
    in a plain-text file, so the request is made here and the token stays in memory.
    """
    url = DEFAULT_BASE_URL + TOKEN_PATH
    r = requests.post(url, headers={"Accept": "*/*", "Authorization": f"ApiKey {key}"},
                      timeout=DEFAULT_TIMEOUT_SECONDS)
    if not r.ok:
        raise HttpError(status_code=r.status_code, method="POST", url=url, response_text="")
    return r.text.strip()


def main() -> int:
    if "--delete" in sys.argv:
        try:
            keyring.delete_password(SERVICE, USER)
            print("Key removed from this computer. Delete it in Garmin Connect too to revoke it.")
        except keyring.errors.PasswordDeleteError:
            print("No key was stored.")
        return 0

    key = getpass.getpass("Paste your Garmin API key (it stays hidden), then press Enter: ").strip()
    if not key or not key.isascii() or not key.isprintable():
        print("That is not a valid key. Nothing was stored.")
        return 1
    try:
        exchange(key)
    except HttpError as e:
        print(f"Garmin did not accept the key (HTTP {e.status_code}). Nothing was stored.")
        return 1
    except requests.RequestException as e:
        print(f"Could not reach Garmin ({type(e).__name__}). Nothing was stored.")
        return 1
    keyring.set_password(SERVICE, USER, key)
    print("Garmin accepted the key. It is stored in Windows Credential Manager.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
