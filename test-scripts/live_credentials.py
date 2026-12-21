"""Credential handling shared by the manual *live* helper scripts.

These scripts talk to the real Schulmanager service. They therefore

* never contain credentials in the repository,
* only run when ``--live`` is passed explicitly,
* take the credentials from the user at run time: the environment variables
  ``SCHULMANAGER_EMAIL`` / ``SCHULMANAGER_PASSWORD`` or an interactive prompt.

The scripts are deliberately not named ``test_*.py`` so that pytest or
``unittest`` discovery never triggers a live login. The offline regression
suite lives in ``tests/``.
"""

from __future__ import annotations

import getpass
import os
import sys


def require_live_opt_in() -> None:
    """Exit unless the caller explicitly asked for a live run."""
    if "--live" not in sys.argv[1:]:
        sys.exit(
            "This helper performs a LIVE login against Schulmanager.\n"
            "Re-run with --live and provide your own credentials via\n"
            "SCHULMANAGER_EMAIL / SCHULMANAGER_PASSWORD or the prompt."
        )


def get_live_credentials() -> tuple[str, str]:
    """Return (email, password) supplied by the user for this run."""
    email = os.environ.get("SCHULMANAGER_EMAIL") or input("Schulmanager e-mail: ").strip()
    password = os.environ.get("SCHULMANAGER_PASSWORD") or getpass.getpass("Schulmanager password: ")
    if not email or not password:
        sys.exit("Email and password are required.")
    return email, password
