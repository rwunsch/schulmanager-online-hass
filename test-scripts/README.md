# Manual helpers and offline tests

Run the repository's offline regression suite from the repository root:

```bash
python -m pip install aiohttp
python -m unittest discover -s tests -v
```

If pytest is installed, `python -m pytest` also collects only the suite in
`tests/` by default.

For pre-installation sign-in problems, use the
[manual login helper](../documentation/Multi_School_Debug_Script_Guide.md).
It reports technical status and an optional school count.

Other scripts in this directory are manual development helpers, including
historical API probes named `test_*.py`. They may connect to real services and
their output may contain private information. Keep their console output and
any old exports local. Use the repository's synthetic tests for routine
development and follow the [support guide](../documentation/Debug_Information_Collection.md)
when reporting an issue.
