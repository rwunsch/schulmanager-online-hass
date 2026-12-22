"""Offline regressions for the beta.3 review findings; real client code, synthetic I/O.

Each test failed before its fix. The number in each class names the finding.
"""
from __future__ import annotations

import asyncio
import base64
from datetime import UTC, datetime, timedelta
import importlib.util
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from test_meetings_parse import load

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components/schulmanager_online"
VERSION = "e3cf8c0506"


def load_client_modules():
    """bundle and api in a private package; only Home Assistant's Platform is stubbed."""
    package = "_schulmanager_review_b3"
    modules = {package: ModuleType(package)}
    modules[package].__path__ = [str(COMPONENT)]
    if "homeassistant.const" not in sys.modules:
        modules["homeassistant"] = ModuleType("homeassistant")
        modules["homeassistant.const"] = ModuleType("homeassistant.const")
        modules["homeassistant.const"].Platform = SimpleNamespace(
            SENSOR="sensor", CALENDAR="calendar", BUTTON="button", TODO="todo",
            BINARY_SENSOR="binary_sensor",
        )
    loaded = {}
    with patch.dict(sys.modules, modules):
        for name in ("const", "bundle", "response_utils", "module_status", "grades_utils", "api"):
            spec = importlib.util.spec_from_file_location(f"{package}.{name}", COMPONENT / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            loaded[name] = module
    return loaded["bundle"], loaded["api"]


bundle, api_module = load_client_modules()
mp = load("meetings_parse")
BERLIN = ZoneInfo("Europe/Berlin")


class Response:
    def __init__(self, *, status=200, data=None):
        self.status, self.data, self.headers = status, data, {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self):
        return self.data


class Session:
    def __init__(self, replies=()):
        self.replies = iter(replies)
        self.posts = []

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))
        return next(self.replies)


def jwt(payload):
    part = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{part}.c2ln"


class FailedDiscoveryIsRetriedTests(unittest.IsolatedAsyncioTestCase):
    """5. a fallback after a failed discovery does not stay for good."""

    async def test_discovery_is_due_again_after_the_gap_while_on_a_fallback(self):
        cache = bundle.BundleVersionCache()
        detect = AsyncMock(side_effect=[bundle.BundleDetectionError("HTML fetch: HTTP 503"), "abcdef1234"])
        with self.assertLogs(bundle._LOGGER, "WARNING"):
            self.assertEqual(await cache.get(detect), bundle.EMERGENCY_BUNDLE_VERSION)
        cache.last_discovery -= bundle.REDISCOVERY_MIN_GAP - timedelta(minutes=1)
        self.assertEqual(await cache.get(detect), bundle.EMERGENCY_BUNDLE_VERSION)
        self.assertEqual(detect.await_count, 1)
        cache.last_discovery -= timedelta(minutes=2)
        self.assertEqual(await cache.get(detect), "abcdef1234")
        self.assertEqual(cache.source, "detected")
        # A detected version is kept again until the server rejects it.
        cache.last_discovery -= timedelta(days=3)
        self.assertEqual(await cache.get(detect), "abcdef1234")
        self.assertEqual(detect.await_count, 2)

    async def test_cancelled_discovery_is_not_counted_as_an_attempt(self):
        cache = bundle.BundleVersionCache()
        cache.version, cache.source = "123456789a", "detected"
        cache.last_discovery = datetime.now() - timedelta(hours=2)
        cache.invalidate("123456789a")
        started = asyncio.Event()

        async def slow():
            started.set()
            await asyncio.sleep(3600)
            return "never"

        caller = asyncio.create_task(cache.get(slow))
        await started.wait()
        caller.cancel()  # the caller's own timeout
        with self.assertRaises(asyncio.CancelledError):
            await caller
        self.assertEqual(cache.discoveries, 0)
        detect = AsyncMock(return_value="abcdef1234")
        self.assertEqual(await cache.get(detect), "abcdef1234")
        detect.assert_awaited_once()


class LateRenewalTests(unittest.IsolatedAsyncioTestCase):
    """11. a late renewal for an old token never replaces a newer token."""

    async def test_renewal_of_a_replaced_token_is_ignored(self):
        renewed = jwt({"exp": int((datetime.now() + timedelta(hours=3)).timestamp())})
        reply = Response(data={"results": [{"status": 200, "data": []}]})
        reply.headers = {"x-new-bearer-token": renewed}
        session = Session(replies=[reply])
        client = api_module.SchulmanagerAPI("synthetic-user", "synthetic-password", session)
        client.token, client.token_expires = "old-token", datetime.now() + timedelta(hours=1)
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        original_post = session.post

        def post(url, **kwargs):
            # While the request is under way, another call logs in again.
            response = original_post(url, **kwargs)
            client.token = "newer-token"
            return response

        session.post = post
        await client._make_api_call([])
        self.assertEqual(session.posts[0][1]["headers"]["Authorization"], "Bearer old-token")
        self.assertEqual(client.token, "newer-token")
        self.assertEqual(client.token_renewals, 0)


class LoginExpiryTests(unittest.IsolatedAsyncioTestCase):
    """4. the session lifetime comes from the login token's ``exp``."""

    async def test_login_takes_the_jwt_expiry(self):
        exp = int((datetime.now() + timedelta(minutes=20)).timestamp())
        for token, expected in ((jwt({"exp": exp}), datetime.fromtimestamp(exp)), ("opaque-token", None)):
            with self.subTest(token=token):
                session = Session(replies=[Response(data={"jwt": token, "user": {"institutionId": 1}})])
                client = api_module.SchulmanagerAPI("synthetic-user", "synthetic-password", session)
                await client.authenticate()
                if expected is None:
                    self.assertAlmostEqual(
                        (client.token_expires - datetime.now()).total_seconds(), 3600, delta=5
                    )
                else:
                    self.assertEqual(client.token_expires, expected)


class PersistentRefusalTests(unittest.IsolatedAsyncioTestCase):
    """1. a persistent HTTP 401 gets one re-login per token, not one per call."""

    async def test_six_calls_against_a_refusing_server(self):
        login = lambda: Response(data={"jwt": "synthetic-token", "user": {"institutionId": 1}})  # noqa: E731
        replies = [login(), Response(status=401, data={}), login(), Response(status=401, data={})]
        replies += [Response(status=401, data={}) for _ in range(5)]
        session = Session(replies=replies)
        client = api_module.SchulmanagerAPI("synthetic-user", "synthetic-password", session)
        client._detect_bundle_version = AsyncMock(return_value=VERSION)
        await client.authenticate()
        with self.assertLogs(api_module._LOGGER, "WARNING"):
            for _ in range(6):
                with self.assertRaises(api_module.SchulmanagerAPIError):
                    await client._make_api_call([{"moduleName": "x", "endpointName": "y"}])
        logins = [url for url, _ in session.posts if url == api_module.LOGIN_URL]
        self.assertEqual(len(logins), 2)


class ParentTalkOwnerTests(unittest.TestCase):
    """8. a parent talk without a student is nobody's; a conference is everyone's."""

    def test_only_conferences_without_student_are_shown_to_everyone(self):
        now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
        rounds = [{"label": "Elternsprechtag", "start": "2027-01-12T14:00:00Z", "end": "2027-01-12T18:00:00Z",
                   "appointments": [{"id": 1, "start": "2027-01-12T15:00:00Z"},
                                    {"id": 2, "start": "2027-01-12T15:10:00Z", "studentId": 101}]}]
        talks, _ = mp.parse_rounds(rounds, BERLIN, now)
        self.assertEqual([t.uid for t in talks if t.for_student(202)], [])
        self.assertEqual([t.uid for t in talks if t.for_student(101)], ["schulmanager_parent_talk_2"])
        [conference] = mp.parse_conferences([{"id": 7, "name": "Konferenz", "start": "2027-01-20T10:00:00Z"}], BERLIN)
        self.assertTrue(conference.for_student(202))


class NaiveTimestampTests(unittest.TestCase):
    """12. a timestamp without offset is local time, as with schedule and exam times."""

    def test_naive_timestamp_is_home_assistant_local_time(self):
        [meeting] = mp.parse_meetings([{"id": 1, "studentId": 101, "start": "2027-01-12T16:30:00"}], BERLIN)
        self.assertEqual(meeting.start, datetime(2027, 1, 12, 16, 30, tzinfo=BERLIN))
        # Explicit offsets are unchanged.
        [meeting] = mp.parse_meetings([{"id": 1, "studentId": 101, "start": "2027-01-12T15:30:00Z"}], BERLIN)
        self.assertEqual(meeting.start, datetime(2027, 1, 12, 15, 30, tzinfo=UTC))


if __name__ == "__main__":
    unittest.main()
