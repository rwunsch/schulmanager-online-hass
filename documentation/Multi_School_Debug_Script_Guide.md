# Multi-school login debug helper

Run this manual check when you need to verify sign-in or school selection
outside Home Assistant. It makes a live login request with an explicit opt-in.
Install the helper's dependencies from the repository root and run it with
`--live`:

```bash
python -m pip install -r test-scripts/requirements.txt
python test-scripts/debug_multi_school.py --live
```

The helper prompts for your sign-in details, with hidden password input. It also
accepts the `SCHULMANAGER_EMAIL` and `SCHULMANAGER_PASSWORD` environment variables.

`school_selection_required` means the account can access multiple schools and
the service expects a school selection. If you already know the school ID, pass
it locally with `--institution-id`. `login_successful` confirms the service issued
a token. `login_rejected` includes the HTTP status, and connection and response
errors have separate results.

The helper prints a JSON summary and creates no dump files. Review the summary
before sharing it and omit the terminal transcript, account details and school
ID. See [Collecting debug information](Debug_Information_Collection.md) for what
to include in a support issue.
