#!/usr/bin/env python3
"""Manually check login and school selection with a status-only summary."""
from __future__ import annotations

import argparse
import asyncio
import json

import aiohttp

from live_credentials import get_live_credentials, require_live_opt_in

LOGIN_URL = "https://login.schulmanager-online.de/api/login"


async def check_login(email: str, password: str, institution_id: int | None) -> dict:
    """Return login status and counts without exposing the response body."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.post(
                LOGIN_URL,
                json={
                    "emailOrUsername": email,
                    "password": password,
                    "mobileApp": False,
                    "institutionId": institution_id,
                },
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    return {"result": "login_rejected", "http_status": response.status}
                data = await response.json()
    except TimeoutError:
        return {"result": "timeout"}
    except (ValueError, aiohttp.ContentTypeError):
        return {"result": "invalid_response"}
    except aiohttp.ClientError:
        return {"result": "cannot_connect"}

    if not isinstance(data, dict):
        return {"result": "invalid_response"}
    accounts = data.get("multipleAccounts")
    if isinstance(accounts, list) and accounts:
        return {"result": "school_selection_required", "school_count": len(accounts)}
    if not (data.get("jwt") or data.get("token")):
        return {"result": "invalid_response"}
    return {"result": "login_successful"}


def main() -> int:
    """Require explicit opt-in before prompting or connecting."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Allow a live login")
    parser.add_argument("--institution-id", type=int, help="School to select during login")
    args = parser.parse_args()
    require_live_opt_in()
    email, password = get_live_credentials()
    summary = asyncio.run(check_login(email, password, args.institution_id))
    print(json.dumps(summary, indent=2))
    return 0 if summary["result"] in {"login_successful", "school_selection_required"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
