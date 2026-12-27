import os
import re
from pathlib import Path
from urllib.parse import quote, urlsplit
from unittest.mock import Mock, patch

import requests
from django.conf import settings as django_settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import translation

from slspanel import settings as project_settings
from streams import views


class CreateUserCommandTests(TestCase):
    """Regression tests for the environment-driven operator account."""

    def setUp(self):
        User.objects.all().delete()

    def _run_with_env(self, **values):
        env = {key: value for key, value in os.environ.items() if key in {"DJANGO_SECRET_KEY", "LANG", "TZ"}}
        env.update(values)
        with patch.dict(os.environ, env, clear=True):
            call_command("create_user")

    def test_configured_username_and_password_create_expected_user(self):
        self._run_with_env(
            REQUIRE_LOGIN="True",
            USERNAME="alice",
            PASSWORD="s3cret",
        )

        self.assertTrue(User.objects.filter(username="alice").exists())
        self.assertFalse(User.objects.filter(username="admin").exists())
        self.assertTrue(User.objects.get(username="alice").check_password("s3cret"))

    def test_existing_user_password_is_updated(self):
        User.objects.create_superuser(username="alice", email="", password="old-password")

        self._run_with_env(
            REQUIRE_LOGIN="True",
            USERNAME="alice",
            PASSWORD="new-password",
        )

        user = User.objects.get(username="alice")
        self.assertTrue(user.check_password("new-password"))
        self.assertFalse(user.check_password("old-password"))

    def test_login_disabled_does_not_create_user(self):
        self._run_with_env(
            REQUIRE_LOGIN="False",
            USERNAME="alice",
            PASSWORD="s3cret",
        )

        self.assertFalse(User.objects.exists())

    def test_login_enabled_without_password_fails_closed(self):
        with self.assertRaises(CommandError):
            self._run_with_env(REQUIRE_LOGIN="True", USERNAME="alice")

        self.assertFalse(User.objects.exists())

    def test_example_password_fails_closed(self):
        with self.assertRaises(CommandError):
            self._run_with_env(REQUIRE_LOGIN="True", USERNAME="alice", PASSWORD="password")

        self.assertFalse(User.objects.exists())

    def test_legacy_default_password_account_blocks_startup(self):
        legacy = User.objects.create_superuser(username="admin", email="", password="password")

        with self.assertRaises(CommandError):
            self._run_with_env(
                REQUIRE_LOGIN="True",
                USERNAME="operator",
                PASSWORD="strong-password",
            )

        legacy.refresh_from_db()
        self.assertTrue(legacy.is_active)
        self.assertTrue(User.objects.filter(username="operator").exists())

    def test_inactive_legacy_default_password_account_does_not_block_startup(self):
        legacy = User.objects.create_superuser(username="admin", email="", password="password")
        legacy.is_active = False
        legacy.save(update_fields=["is_active"])

        self._run_with_env(
            REQUIRE_LOGIN="True",
            USERNAME="operator",
            PASSWORD="strong-password",
        )

        legacy.refresh_from_db()
        self.assertFalse(legacy.is_active)
        self.assertTrue(User.objects.filter(username="operator").exists())

    def test_default_require_login_is_disabled(self):
        # The imported settings value depends on the test process environment.
        # The command default is the startup contract that matters here.
        self._run_with_env(USERNAME="alice", PASSWORD="s3cret")

        self.assertFalse(User.objects.exists())

    def test_legacy_web_credentials_are_supported(self):
        self._run_with_env(
            REQUIRE_LOGIN="True",
            WEB_USERNAME="legacy",
            WEB_PASSWORD="legacy-password",
        )

        user = User.objects.get(username="legacy")
        self.assertTrue(user.check_password("legacy-password"))

    def test_documented_credentials_take_precedence_over_legacy_names(self):
        self._run_with_env(
            REQUIRE_LOGIN="True",
            USERNAME="documented",
            PASSWORD="documented-password",
            WEB_USERNAME="legacy",
            WEB_PASSWORD="legacy-password",
        )

        self.assertTrue(User.objects.filter(username="documented").exists())
        self.assertFalse(User.objects.filter(username="legacy").exists())


class LanguageConfigurationTests(TestCase):
    """Unsupported process locales must not prevent the application from starting."""

    def test_language_normalization_accepts_documented_and_common_values(self):
        cases = {
            "en": "en",
            "de": "de",
            "DE": "de",
            "de_DE.UTF-8": "de",
            "en_US.UTF-8": "en",
            "C.UTF-8": "en",
            "POSIX": "en",
            "fr_FR.UTF-8": "en",
            "": "en",
            None: "en",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(project_settings.normalize_language_code(raw), expected)

    def test_middleware_uses_configured_language_not_raw_environment(self):
        from slspanel.middlewares import ForceEnvLanguageMiddleware

        with patch.dict(os.environ, {"LANG": "en"}):
            with override_settings(LANGUAGE_CODE="de"):
                middleware = ForceEnvLanguageMiddleware(
                    lambda request: __import__("django.http", fromlist=["HttpResponse"]).HttpResponse(
                        translation.get_language()
                    )
                )
                response = middleware(RequestFactory().get("/"))

        self.assertEqual(response.content.decode(), "de")

    @override_settings(LANGUAGE_CODE="de")
    def test_root_redirect_uses_configured_language(self):
        response = Client().get("/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/de/")


STREAM = {
    "id": 7,
    "publisher_key": "pub",
    "name": "desc",
    "description": "desc",
    "stats_key_hint": "7f3a",
    "max_bitrate_kbps": None,
    "max_players": None,
    "takeover": 1,
    "active": True,
    "player_keys": ["play"],
    "state": "live",
    "players": 1,
}


def _api(responses):
    """A call_api stand-in answering (method, endpoint) from a dict and recording calls."""
    calls = []

    def fake(method, endpoint, data=None):
        calls.append((method, endpoint, data))
        return responses.get((method, endpoint), (404, {}))

    return fake, calls


@override_settings(LANGUAGE_CODE="en")
class IndexTemplateTests(TestCase):
    """The index renders sls-srtla streams with publish, player and stats URLs."""

    def setUp(self):
        capability = patch("streams.views._server_capabilities", return_value=(False, False, "disabled"))
        capability.start()
        self.addCleanup(capability.stop)

    @override_settings(
        REQUIRE_LOGIN=False,
        SLS_DOMAIN_IP="stream.example",
        SLS_STATS_DOMAIN_IP="stats.example",
        SLS_STATS_PUBLIC_DOMAIN_IP="",
        SLS_STATS_PORT=8080,
        SLS_STATS_SCHEME="https",
        SRT_PUBLISH_PORT=4001,
        SRT_PLAYER_PORT=4000,
        SRTLA_PUBLISH_PORT=5000,
    )
    def test_statistics_urls_use_statistics_domain(self):
        with patch("streams.views._fetch_streams", return_value=[STREAM]):
            with translation.override("en"):
                response = Client().get("/en/")

        content = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("https://stats.example:8080/stats?key=&hellip;", content)
        self.assertIn("Stats key hint: 7f3a", content)
        self.assertNotIn("https://stream.example:8080/stats", content)
        self.assertIn("srt://stream.example:4001?streamid=pub", content)
        self.assertIn("srtla://stream.example:5000?streamid=pub", content)
        self.assertIn("srt://stream.example:4000?streamid=play", content)
        self.assertIn("/en/delete-stream/7/", content)
        self.assertIn("/en/delete-player/7/", content)
        self.assertIn('name="player_key" value="play"', content)
        self.assertIn("/en/rotate-stats-key/7/", content)

    @override_settings(
        REQUIRE_LOGIN=False,
        SLS_DOMAIN_IP="stream.example",
        SLS_STATS_DOMAIN_IP="internal.example",
        SLS_STATS_PUBLIC_DOMAIN_IP="public.example",
        SLS_STATS_PORT=8080,
        SLS_STATS_SCHEME="https",
    )
    def test_statistics_urls_use_public_domain(self):
        with patch("streams.views._fetch_streams", return_value=[STREAM]):
            with translation.override("en"):
                response = Client().get("/en/")

        content = response.content.decode()
        self.assertIn("https://public.example:8080/stats", content)
        self.assertNotIn("https://internal.example:8080/stats", content)

    @override_settings(REQUIRE_LOGIN=False, SLS_DOMAIN_IP="stream.example", SRT_PLAYER_PORT=4000)
    def test_imported_slash_player_key_has_encoded_url_and_post_delete(self):
        stream = dict(STREAM, player_keys=["srt-handy/live_123456"])
        with patch("streams.views._fetch_streams", return_value=[stream]):
            with patch("streams.views._server_capabilities", return_value=(False, False, "disabled")):
                response = Client().get("/en/")

        content = response.content.decode()
        self.assertIn("srt-handy/live_123456", content)
        self.assertIn("streamid=srt-handy%2Flive_123456", content)
        self.assertNotIn("streamid=srt-handy/live_123456", content)
        self.assertIn('action="/en/delete-player/7/"', content)
        self.assertIn('name="player_key" value="srt-handy/live_123456"', content)

    @override_settings(REQUIRE_LOGIN=False)
    def test_index_surfaces_stream_fetch_failure(self):
        with patch("streams.views._fetch_streams", return_value=None):
            with translation.override("en"):
                response = Client().get("/en/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Failed to fetch streams from the SLS API.")

    @override_settings(
        REQUIRE_LOGIN=False,
        SLS_DOMAIN_IP="stream.example",
        SLS_STATS_DOMAIN_IP="",
        SLS_STATS_PUBLIC_DOMAIN_IP="",
        SLS_STATS_PORT=8080,
        SLS_STATS_SCHEME="http",
    )
    def test_empty_statistics_domain_falls_back_to_stream_domain(self):
        with patch("streams.views._fetch_streams", return_value=[STREAM]):
            with translation.override("en"):
                response = Client().get("/en/")

        self.assertContains(response, "http://stream.example:8080/stats")

    @override_settings(REQUIRE_LOGIN=False)
    def test_mobile_viewport_is_declared(self):
        with patch("streams.views._fetch_streams", return_value=[]):
            with translation.override("en"):
                response = Client().get("/en/")

        self.assertContains(
            response,
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
        )
        self.assertContains(response, 'data-bs-theme="dark"')

    def test_fetch_streams_reads_the_v1_stream_list(self):
        fake, calls = _api({("GET", "/api/v1/streams"): (200, [STREAM, "junk", {"no": "id"}])})
        with patch("streams.views.call_api", side_effect=fake):
            streams = views._fetch_streams()

        self.assertEqual(streams, [STREAM])
        self.assertEqual(calls[0][:2], ("GET", "/api/v1/streams"))

    def test_fetch_streams_rejects_a_non_list_body(self):
        with patch("streams.views.call_api", return_value=(200, {"data": []})):
            self.assertIsNone(views._fetch_streams())


class InitConfigTests(TestCase):
    """The persisted configuration must use the normalized Django language."""

    @override_settings(LANGUAGE_CODE="de")
    def test_initconfig_uses_normalized_language(self):
        from streams.models import Configuration

        call_command("initconfig")

        self.assertEqual(Configuration.objects.get(id=1).language, "de")


@override_settings(LANGUAGE_CODE="en")
class SessionLifecycleTests(TestCase):
    """Logout must revoke the session, not only clear the browser cookie."""

    @override_settings(REQUIRE_LOGIN=True)
    def test_logout_revokes_replayed_session_cookie(self):
        User.objects.create_superuser(username="alice", email="", password="pw")
        client = Client()
        self.assertTrue(client.login(username="alice", password="pw"))
        session_cookie = client.cookies[django_settings.SESSION_COOKIE_NAME].value

        self.assertEqual(client.get("/en/logout/").status_code, 302)

        replay = Client()
        replay.cookies[django_settings.SESSION_COOKIE_NAME] = session_cookie
        response = replay.get("/en/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/en/login/", response.url)


@override_settings(LANGUAGE_CODE="en")
class InputValidationTests(TestCase):
    """Security regression tests for paths and keys that reach the SLS API."""

    def test_stream_key_rejects_trailing_newline(self):
        from streams.views import _is_valid_stream_key

        self.assertFalse(_is_valid_stream_key("play\n"))

    def test_server_key_follows_the_sls_srtla_rule(self):
        self.assertTrue(views._is_server_key("live_hsgif789"))
        self.assertTrue(views._is_server_key("imported:key"))
        self.assertFalse(views._is_server_key("live/stream"))
        self.assertFalse(views._is_server_key("a,b"))
        self.assertFalse(views._is_server_key("bad..key"))
        self.assertFalse(views._is_server_key("play\n"))

    def test_endpoint_rejects_trailing_newline(self):
        from streams.views import _is_safe_endpoint

        self.assertFalse(_is_safe_endpoint("/api/v1/streams\n"))

    def test_endpoint_is_limited_to_the_v1_api(self):
        self.assertTrue(views._is_safe_endpoint("/api/v1/streams/1/players"))
        self.assertFalse(views._is_safe_endpoint("/api/stream-ids"))
        self.assertFalse(views._is_safe_endpoint("/api/v1/../healthz"))

    @override_settings(REQUIRE_LOGIN=False)
    def test_stats_proxy_uses_the_authenticated_v1_stats_route(self):
        payload = {"schema": "stats.v1", "publisher": "live_ok", "publisher_connected": True}
        with patch("streams.views.call_api", return_value=(200, payload)) as api:
            result = Client().get("/en/sls-stats/live_ok/")

        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), payload)
        api.assert_called_once_with("GET", "/api/v1/stats/live_ok")

    @override_settings(REQUIRE_LOGIN=False)
    def test_stats_proxy_encodes_the_publisher_key(self):
        with patch("streams.views.call_api", return_value=(200, {})) as api:
            Client().get("/en/sls-stats/key%3Awith%25/")

        api.assert_called_once_with("GET", "/api/v1/stats/key%3Awith%25")

    @override_settings(REQUIRE_LOGIN=False)
    def test_stats_proxy_accepts_a_key_with_a_tilde(self):
        # quote() keeps `~` (an unreserved character), so the endpoint filter must allow it.
        with patch("streams.views.requests.get") as get:
            get.return_value = Mock(status_code=200, content=b"{}", json=Mock(return_value={}))
            result = Client().get("/en/sls-stats/live~camera/")

        self.assertEqual(result.status_code, 200)
        self.assertTrue(get.call_args.args[0].endswith("/api/v1/stats/live~camera"))

    @override_settings(REQUIRE_LOGIN=False)
    def test_stats_proxy_rejects_non_object_response(self):
        with patch("streams.views.call_api", return_value=(200, [1, 2])):
            result = Client().get("/en/sls-stats/live_ok/")

        self.assertEqual(result.status_code, 502)
        self.assertEqual(result.json()["status"], "error")

    @override_settings(REQUIRE_LOGIN=False)
    def test_stats_proxy_reports_an_unknown_stream(self):
        with patch("streams.views.call_api", return_value=(404, {"status": 404})):
            result = Client().get("/en/sls-stats/live_gone/")

        self.assertEqual(result.status_code, 404)

    @override_settings(REQUIRE_LOGIN=False)
    def test_streams_status_reports_fetch_failure(self):
        with patch("streams.views._fetch_streams", return_value=None):
            response = Client().get("/en/api/streams-status/")

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["status"], "error")

    @override_settings(REQUIRE_LOGIN=False)
    def test_streams_status_lists_publishers_and_players(self):
        with patch("streams.views._fetch_streams", return_value=[STREAM]):
            response = Client().get("/en/api/streams-status/")

        self.assertEqual(
            response.json()["streams"],
            [{"id": 7, "publisher": "pub", "player": ["play"], "description": "desc", "state": "live"}],
        )

    @override_settings(REQUIRE_LOGIN=False)
    def test_create_stream_posts_a_v1_stream_and_shows_the_stats_key_once(self):
        created = {"id": 3, "publisher_key": "live_ok", "stats_key": "sts_secret", "player_keys": ["play_ok"]}
        fake, calls = _api({("POST", "/api/v1/streams"): (201, created)})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/create-stream/",
                {"publisher": "live_ok", "player": "play_ok", "description": "Cam 1"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            calls[0][2],
            {"publisher_key": "live_ok", "player_keys": ["play_ok"], "name": "Cam 1", "description": "Cam 1"},
        )
        self.assertContains(response, "stats?key=sts_secret&amp;slsstats")
        self.assertContains(response, "stats?key=sts_secret&amp;openirlstats")

    @override_settings(REQUIRE_LOGIN=False)
    def test_create_stream_reports_a_duplicate_publisher_key(self):
        with patch("streams.views.call_api", return_value=(409, {"status": 409})):
            response = Client().post("/en/create-stream/", {"publisher": "live_ok", "player": "play_ok"})

        self.assertContains(response, "Publisher key already exists")

    @override_settings(REQUIRE_LOGIN=False)
    def test_create_stream_rejects_equal_publisher_and_player_key(self):
        with patch("streams.views.call_api") as api:
            response = Client().post("/en/create-stream/", {"publisher": "same", "player": "same"})

        self.assertContains(response, "Publisher and player key must differ")
        api.assert_not_called()

    @override_settings(REQUIRE_LOGIN=False)
    def test_add_player_appends_to_the_player_key_list(self):
        fake, calls = _api({
            ("GET", "/api/v1/streams/7"): (200, STREAM),
            ("PUT", "/api/v1/streams/7/players/play_two"): (201, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/add-player/", {"stream_id": "7", "player_key": "play_two", "confirm": ""}
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls[-1], ("PUT", "/api/v1/streams/7/players/play_two", {}))

    @override_settings(REQUIRE_LOGIN=False)
    def test_add_player_requires_a_numeric_stream_id(self):
        response = Client().post("/en/add-player/", {"stream_id": "../escape", "player_key": "play_ok"})

        self.assertEqual(response.status_code, 400)

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_stream_deletes_by_id(self):
        fake, calls = _api({("DELETE", "/api/v1/streams/7"): (204, {})})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/delete-stream/7/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls, [("DELETE", "/api/v1/streams/7", None)])

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_stream_explains_a_missing_admin_permission(self):
        with patch("streams.views.call_api", return_value=(403, {})):
            response = Client().post("/en/delete-stream/7/")

        self.assertEqual(response.status_code, 502)
        self.assertIn(b"admin", response.content)

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_stream_reports_delete_failure(self):
        with patch("streams.views.call_api", return_value=(429, {})):
            response = Client().post("/en/delete-stream/7/")

        self.assertEqual(response.status_code, 502)

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_stream_accepts_not_found(self):
        with patch("streams.views.call_api", return_value=(404, {})):
            response = Client().post("/en/delete-stream/7/")

        self.assertEqual(response.status_code, 302)

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_player_removes_only_that_key(self):
        fake, calls = _api({
            ("DELETE", "/api/v1/streams/7/players/play"): (204, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/delete-player/7/play/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls, [("DELETE", "/api/v1/streams/7/players/play", None)])

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_player_reports_api_failure(self):
        fake, _calls = _api({
            ("DELETE", "/api/v1/streams/7/players/play"): (403, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/delete-player/7/play/")

        self.assertEqual(response.status_code, 502)

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_player_of_an_unknown_key_is_a_no_op(self):
        fake, calls = _api({
            ("DELETE", "/api/v1/streams/7/players/other"): (404, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/delete-player/7/other/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls, [("DELETE", "/api/v1/streams/7/players/other", None)])

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_imported_slash_player_key_by_post(self):
        fake, calls = _api({
            ("DELETE", "/api/v1/streams/7/players/srt-handy%2Flive_123456"): (204, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/delete-player/7/", {"player_key": "srt-handy/live_123456"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls, [
            ("DELETE", "/api/v1/streams/7/players/srt-handy%2Flive_123456", None)
        ])

    @override_settings(REQUIRE_LOGIN=False)
    def test_delete_player_encodes_a_single_dot_when_building_the_request(self):
        fake, calls = _api({
            ("DELETE", "/api/v1/streams/7/players/%2E"): (204, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/delete-player/7/", {"player_key": "."})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls, [("DELETE", "/api/v1/streams/7/players/%2E", None)])

    def test_call_api_preserves_an_encoded_dot_segment_beyond_requests_preparation(self):
        response = Mock(status_code=204, content=b"")
        response.json.return_value = {}
        with patch(
            "streams.views.requests.Session.send", autospec=True, return_value=response
        ) as send:
            code, _ = views.call_api("DELETE", "/api/v1/streams/7/players/%2E")

        self.assertEqual(code, 204)
        prepared = send.call_args.args[1]
        self.assertEqual(prepared.path_url, "/api/v1/streams/7/players/%2E")
        self.assertTrue(prepared.url.endswith("/api/v1/streams/7/players/%2E"))

    @override_settings(REQUIRE_LOGIN=False)
    def test_add_player_preserves_imported_slash_player_keys(self):
        stream = dict(STREAM, player_keys=["srt-handy/live_123456"])
        fake, calls = _api({
            ("GET", "/api/v1/streams/7"): (200, stream),
            ("PUT", "/api/v1/streams/7/players/play_new"): (201, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/add-player/",
                {"stream_id": "7", "player_key": "play_new", "confirm": ""},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls[-1], ("PUT", "/api/v1/streams/7/players/play_new", {}))

    @override_settings(REQUIRE_LOGIN=False)
    def test_post_delete_player_rejects_traversal(self):
        for player_key in ("../escape", "safe/./escape", "safe//escape"):
            with self.subTest(player_key=player_key):
                with patch("streams.views.call_api") as api:
                    response = Client().post(
                        "/en/delete-player/7/", {"player_key": player_key}
                    )

                self.assertEqual(response.status_code, 400)
                api.assert_not_called()

    @override_settings(REQUIRE_LOGIN=False)
    def test_rotate_stats_key_shows_the_new_key(self):
        fake, _calls = _api({
            ("POST", "/api/v1/streams/7/rotate-stats-key"): (200, {"id": 7, "stats_key": "sts_new_key"}),
            ("GET", "/api/v1/streams/7"): (200, STREAM),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/rotate-stats-key/7/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "stats?key=sts_new_key")

    @override_settings(REQUIRE_LOGIN=False)
    def test_stats_rejects_traversal_like_publisher_key(self):
        with translation.override("en"):
            response = Client().get("/en/sls-stats/bad..key/")

        self.assertEqual(response.status_code, 400)

    @override_settings(REQUIRE_LOGIN=False)
    def test_create_stream_rejects_traversal_like_publisher_key(self):
        with translation.override("en"):
            response = Client().post(
                "/en/create-stream/",
                {"publisher": "../escape", "player": "play_ok", "description": ""},
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invalid publisher key.")

    @override_settings(REQUIRE_LOGIN=False)
    def test_add_player_rejects_traversal_like_player_key(self):
        with translation.override("en"):
            response = Client().post(
                "/en/add-player/",
                {"stream_id": "7", "player_key": "../escape", "confirm": ""},
            )

        self.assertEqual(response.status_code, 400)

    def test_call_api_logs_but_does_not_return_exception_details(self):
        with self.assertLogs("streams.views", level="WARNING") as logs:
            with patch(
                "streams.views.requests.get",
                side_effect=requests.ConnectionError("internal detail"),
            ):
                code, payload = views.call_api("GET", "/api/v1/streams")

        self.assertIsNone(code)
        self.assertEqual(payload, {})
        self.assertNotIn("internal detail", str(payload))
        self.assertIn("SLS API request failed", "\n".join(logs.output))

    def test_call_api_does_not_log_player_keys(self):
        endpoint = views._player_api_endpoint(7, "srt-handy/play_secret")
        error = requests.ConnectionError(f"Max retries exceeded with url: {endpoint} (refused)")
        with self.assertLogs("streams.views", level="WARNING") as logs:
            with patch("streams.views.requests.delete", side_effect=error):
                views.call_api("DELETE", endpoint)

        output = "\n".join(logs.output)
        self.assertNotIn("play_secret", output)
        self.assertIn("DELETE /api/v1/streams/7/players/<key>", output)
        self.assertIn("(refused)", output)

    def test_call_api_treats_a_non_json_body_as_a_failure(self):
        response = Mock(status_code=200, content=b"<html>")
        response.json.side_effect = ValueError("not json")
        with self.assertLogs("streams.views", level="WARNING"):
            with patch("streams.views.requests.get", return_value=response):
                code, payload = views.call_api("GET", "/api/v1/streams")

        self.assertIsNone(code)
        self.assertEqual(payload, {})

    def test_call_api_supports_individual_player_put(self):
        response = Mock(status_code=201, content=b"{}")
        response.json.return_value = {}
        with patch("streams.views.requests.put", return_value=response) as put:
            code, _payload = views.call_api(
                "PUT", "/api/v1/streams/7/players/play_new", {}
            )

        self.assertEqual(code, 201)
        put.assert_called_once()


VALID_KEYS = (
    "abcXYZ0123", "live_stream1", "group-stream1", "group.stream1",
    "srt-handy_live_123456", "a.b-c_D9", "a", "k" * 200,
)
INVALID_KEYS = (
    "live/stream1", "group/stream1", "../stream", "group..stream", "live stream1",
    "live\\stream1", "live\nstream1", "stream\n", "stream\r\n", "live\tstream",
    "live%2Fstream", "live%2fstream", "live%252Fstream", "live\u2215stream", "live\uff0fstream",
    "key?x", "key#x", "key&x", "key,x", "key:x", "k\u00e4y", "k" * 201,
)
# Keys the server may already hold but the panel would not create.
IMPORTED_KEY = "imported:key+1"


@override_settings(REQUIRE_LOGIN=False, LANGUAGE_CODE="en")
class StreamKeyInputTests(TestCase):
    """Rules, messages and form guidance for newly created keys (issue #102)."""

    def _create(self, publisher, player):
        created = {"id": 3, "publisher_key": publisher, "stats_key": "sts_secret"}
        fake, calls = _api({("POST", "/api/v1/streams"): (201, created)})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {"publisher": publisher, "player": player})
        return response, calls

    def _add_player(self, player_key, stream=STREAM):
        fake, calls = _api({
            ("GET", "/api/v1/streams/7"): (200, stream),
            ("PUT", f"/api/v1/streams/7/players/{quote(player_key, safe='')}"): (201, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/add-player/", {"stream_id": "7", "player_key": player_key, "confirm": ""}
            )
        return response, calls

    def test_valid_keys_are_accepted(self):
        for key in VALID_KEYS:
            with self.subTest(key=key):
                self.assertTrue(views._is_valid_stream_key(key))

    def test_invalid_keys_are_rejected(self):
        for key in (*INVALID_KEYS, "", None):
            with self.subTest(key=key):
                self.assertFalse(views._is_valid_stream_key(key))

    def test_create_stream_forwards_valid_keys_unchanged(self):
        for key in VALID_KEYS:
            with self.subTest(key=key):
                response, calls = self._create(key, "play_ok")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(calls[0][2], {"publisher_key": key, "player_keys": ["play_ok"]})
                response, calls = self._create("live_ok", key)
                self.assertEqual(calls[0][2], {"publisher_key": "live_ok", "player_keys": [key]})

    def test_create_stream_names_the_invalid_publisher_key_without_an_api_call(self):
        for key in INVALID_KEYS:
            with self.subTest(key=key):
                response, calls = self._create(key, "play_ok")
                self.assertContains(response, views.INVALID_PUBLISHER_KEY_ERROR)
                self.assertNotContains(response, "Invalid player key.")
                self.assertEqual(calls, [])

    def test_create_stream_names_the_invalid_player_key_without_an_api_call(self):
        for key in INVALID_KEYS:
            with self.subTest(key=key):
                response, calls = self._create("live_ok", key)
                self.assertContains(response, views.INVALID_PLAYER_KEY_ERROR)
                self.assertNotContains(response, "Invalid publisher key.")
                self.assertEqual(calls, [])

    def test_create_stream_still_generates_omitted_keys(self):
        _response, calls = self._create("", "")
        self.assertRegex(calls[0][2]["publisher_key"], r"\Alive_[0-9a-f]{32}\Z")
        self.assertRegex(calls[0][2]["player_keys"][0], r"\Aplay_[0-9a-f]{32}\Z")

    def test_add_player_accepts_a_valid_key(self):
        for key in VALID_KEYS:
            with self.subTest(key=key):
                response, calls = self._add_player(key)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(calls[-1], (
                    "PUT", f"/api/v1/streams/7/players/{quote(key, safe='')}", {}
                ))

    def test_add_player_rejects_an_invalid_key_without_an_api_call(self):
        for key in (*INVALID_KEYS, ""):
            with self.subTest(key=key):
                response, calls = self._add_player(key)
                self.assertContains(response, views.INVALID_PLAYER_KEY_ERROR, status_code=400)
                self.assertEqual(calls, [])

    def test_add_player_still_rejects_the_publisher_key(self):
        response, calls = self._add_player("pub")
        self.assertContains(response, "Publisher and player key must differ")
        self.assertEqual([call[0] for call in calls], ["GET"])

    def test_imported_server_keys_are_kept_and_deletable(self):
        stream = dict(STREAM, player_keys=[IMPORTED_KEY])
        _response, calls = self._add_player("play_new", stream)
        self.assertEqual(calls[-1], ("PUT", "/api/v1/streams/7/players/play_new", {}))

        encoded_key = quote(IMPORTED_KEY, safe='')
        fake, calls = _api({
            ("DELETE", f"/api/v1/streams/7/players/{encoded_key}"): (204, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(f"/en/delete-player/7/{IMPORTED_KEY}/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls, [
            ("DELETE", f"/api/v1/streams/7/players/{encoded_key}", None)
        ])

    def _assert_guidance(self, content, field):
        self.assertIn(f'aria-describedby="{field}_help"', content)
        self.assertIn(f'<div id="{field}_help" class="form-text">Allowed characters:', content)

    def test_forms_describe_and_constrain_the_key_fields(self):
        client = Client()
        for url, fields in (
            ("/en/create-stream/", ("publisher", "player")),
            ("/en/add-player/?stream_id=7", ("player_key",)),
        ):
            with self.subTest(url=url):
                with patch("streams.views._server_capabilities", return_value=(False, False, "disabled")):
                    content = client.get(url).content.decode()
                for field in fields:
                    self._assert_guidance(content, field)
                self.assertEqual(content.count('maxlength="200"'), len(fields))
                patterns = re.findall(r'pattern="([^"]+)"', content)
                self.assertEqual(len(patterns), len(fields))
                # The browser rule must agree with the binding server rule.
                for pattern in patterns:
                    for key in (*VALID_KEYS, *INVALID_KEYS[:-1]):
                        self.assertEqual(
                            bool(re.fullmatch(pattern, key)), views._is_valid_stream_key(key), key
                        )

    def test_new_texts_are_translated_in_both_catalogs(self):
        root = Path(views.__file__).resolve().parent.parent
        hint_template = (root / "templates" / "stream_key_hint.html").read_text(encoding="utf-8")
        hint = re.search(r'trans "([^"]+)"', hint_template).group(1)
        for language in ("de", "en"):
            catalog = (root / "locale" / language / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
            for msgid in (views.INVALID_PUBLISHER_KEY_ERROR, views.INVALID_PLAYER_KEY_ERROR, hint):
                with self.subTest(language=language, msgid=msgid):
                    self.assertRegex(catalog, f'msgid "{re.escape(msgid)}"\nmsgstr "[^"]+"')


@override_settings(REQUIRE_LOGIN=False, LANGUAGE_CODE="en")
class LegacyPublisherAliasTests(TestCase):
    ENABLED = {
        "capabilities": {
            "legacy_publisher_aliases": {"supported": True, "enabled": True}
        }
    }
    DISABLED = {
        "capabilities": {
            "legacy_publisher_aliases": {"supported": True, "enabled": False}
        }
    }

    def test_capability_uses_exact_support_and_enablement_fields(self):
        cases = (
            ({}, (False, False)),
            ({"capabilities": {}}, (False, False)),
            ({"capabilities": {"legacy_publisher_aliases": {"supported": True}}}, (False, False)),
            (self.DISABLED, (True, False)),
            (self.ENABLED, (True, True)),
            ({
                "capabilities": {
                    "legacy_publisher_aliases": {"supported": False, "enabled": True}
                }
            }, (False, False)),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload):
                with patch("streams.views.call_api", return_value=(200, payload)) as api:
                    self.assertEqual(views._legacy_alias_capability(), expected)
                api.assert_called_once_with("GET", "/api/v1/server")

    def test_older_backend_hides_aliases_and_preserves_player_controls(self):
        fake, calls = _api({
            ("GET", "/api/v1/streams"): (200, [STREAM]),
            ("GET", "/api/v1/server"): (404, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        self.assertContains(response, "Add Player")
        self.assertNotContains(response, "Legacy publisher aliases")
        self.assertFalse(any("publisher-aliases" in call[1] for call in calls))

    def test_disabled_backend_shows_status_without_creation_field(self):
        with patch("streams.views.call_api", return_value=(200, self.DISABLED)):
            response = Client().get("/en/create-stream/")

        self.assertContains(response, "supported by the server but disabled")
        self.assertNotContains(response, 'name="publisher_aliases"')

    def test_enabled_index_lists_safe_alias_metadata_and_numeric_delete(self):
        aliases = [{"id": 11, "alias_hint": "srt-h…3456", "created_at": "2026-12-27T10:00:00Z"}]
        fake, calls = _api({
            ("GET", "/api/v1/streams"): (200, [STREAM]),
            ("GET", "/api/v1/server"): (200, self.ENABLED),
            ("GET", "/api/v1/publisher-aliases"): (200, [
                {"stream_id": 7, "id": 11, "alias_hint": "srt-h…3456", "created_at": "2026-12-27T10:00:00Z"},
            ]),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        self.assertContains(response, "Legacy publisher aliases")
        self.assertContains(response, "srt-h…3456")
        self.assertContains(response, "2026-12-27T10:00:00Z")
        self.assertContains(response, "ID: 11")
        self.assertContains(response, 'action="/en/delete-publisher-alias/7/11/"')
        self.assertIn(("GET", "/api/v1/publisher-aliases", None), calls)
        self.assertNotIn(
            ("GET", "/api/v1/streams/7/publisher-aliases", None), calls
        )

    def test_create_stream_forwards_exact_aliases_in_the_same_request(self):
        created = {"id": 3, "publisher_key": "live_ok", "stats_key": "sts_secret"}
        fake, calls = _api({
            ("GET", "/api/v1/server"): (200, self.ENABLED),
            ("POST", "/api/v1/streams"): (201, created),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {
                "publisher": "live_ok",
                "player": "play_ok",
                "publisher_aliases": "srt-handy/live_123456\nCaseSensitive/Other_Key",
            })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls[-2], ("POST", "/api/v1/streams", {
            "publisher_key": "live_ok",
            "player_keys": ["play_ok"],
            "publisher_aliases": ["srt-handy/live_123456", "CaseSensitive/Other_Key"],
        }))
        self.assertEqual(calls[-1], ("GET", "/api/v1/server", None))

    def test_create_stream_with_aliases_requires_an_enabled_backend(self):
        fake, calls = _api({("GET", "/api/v1/server"): (200, self.DISABLED)})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {
                "publisher": "live_ok",
                "player": "play_ok",
                "publisher_aliases": "srt-handy/live_123456",
            })

        self.assertContains(response, "not supported or enabled")
        self.assertEqual([call[:2] for call in calls], [("GET", "/api/v1/server")])

    def test_add_alias_posts_exact_value_and_accepts_safe_created_object(self):
        created = {"id": 12, "alias_hint": "srt-h…3456", "created_at": "2026-12-27T10:00:00Z"}
        fake, calls = _api({
            ("GET", "/api/v1/server"): (200, self.ENABLED),
            ("POST", "/api/v1/streams/7/publisher-aliases"): (201, created),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/add-publisher-alias/7/", {"alias": "srt-handy/live_123456"}
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls[-1], (
            "POST", "/api/v1/streams/7/publisher-aliases", {"alias": "srt-handy/live_123456"}
        ))

    def test_add_alias_is_rejected_when_disabled(self):
        fake, calls = _api({("GET", "/api/v1/server"): (200, self.DISABLED)})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/add-publisher-alias/7/", {"alias": "srt-handy/live_123456"}
            )

        self.assertEqual(response.status_code, 400)
        self.assertEqual([call[:2] for call in calls], [("GET", "/api/v1/server")])

    def test_delete_alias_uses_the_numeric_resource_id(self):
        fake, calls = _api({
            ("GET", "/api/v1/server"): (200, self.ENABLED),
            ("DELETE", "/api/v1/streams/7/publisher-aliases/11"): (204, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/delete-publisher-alias/7/11/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(calls[-1], (
            "DELETE", "/api/v1/streams/7/publisher-aliases/11", None
        ))

    def test_add_alias_conflict_is_shown_in_alias_management(self):
        fake, _calls = _api({
            ("GET", "/api/v1/server"): (200, self.ENABLED),
            ("POST", "/api/v1/streams/7/publisher-aliases"): (409, {}),
            ("GET", "/api/v1/streams"): (200, [STREAM]),
            ("GET", "/api/v1/publisher-aliases"): (200, []),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post(
                "/en/add-publisher-alias/7/", {"alias": "srt-handy/live_123456"}
            )

        self.assertContains(response, "already exists or conflicts")
        self.assertContains(response, "Legacy publisher aliases")

    def test_alias_validation_rejects_unsafe_paths(self):
        valid = ("srt-handy/live_123456", "CaseSensitive/Other_Key", "group.stream/one-two_3")
        invalid = (
            "", None, "/leading", "trailing/", "double//slash", ".", "..",
            "../escape", "safe/../escape", "safe/./escape", "back\\slash",
            "encoded%2Fslash", "encoded%252Fslash", "live\u2215stream", "live\uff0fstream",
            "wild*/card", "white space", "line\nbreak", "tab\tkey", "null\x00key",
            "key?x", "key#x", "single-token", "safe/.hidden/x", "safe/foo./x",
            "safe/a..b/x", "k" * 257, "example.com:8080/feed",
            "live/feed~1", "live/feed:1", "live/feed+1", "example.com:8080/feed",
            "live/feed~1", "live/feed:1", "live/feed+1",
        )
        for alias in valid:
            self.assertTrue(views._is_valid_publisher_alias(alias), alias)
        for alias in invalid:
            self.assertFalse(views._is_valid_publisher_alias(alias), alias)

    def test_invalid_alias_is_rejected_before_any_api_call(self):
        with patch("streams.views.call_api") as api:
            response = Client().post("/en/add-publisher-alias/7/", {"alias": "../escape"})

        self.assertContains(response, "Invalid publisher alias", status_code=400)
        api.assert_not_called()

    def test_duplicate_aliases_are_rejected_before_stream_creation_and_kept_in_form(self):
        fake, calls = _api({("GET", "/api/v1/server"): (200, self.ENABLED)})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {
                "publisher": "live_ok",
                "player": "play_ok",
                "publisher_aliases": "same/alias\r\nsame/alias",
            })

        self.assertContains(response, "Publisher aliases must be unique")
        self.assertContains(response, 'name="publisher_aliases"')
        self.assertContains(response, ">same/alias\r\nsame/alias</textarea>")
        self.assertEqual([call[:2] for call in calls], [("GET", "/api/v1/server")])

    def test_publisher_validation_error_keeps_entered_alias_editor(self):
        fake, calls = _api({("GET", "/api/v1/server"): (200, self.ENABLED)})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {
                "publisher": "../escape",
                "player": "play_ok",
                "publisher_aliases": "srt-handy/live_123456",
            })

        self.assertContains(response, views.INVALID_PUBLISHER_KEY_ERROR)
        self.assertContains(response, 'name="publisher_aliases"')
        self.assertContains(response, ">srt-handy/live_123456</textarea>")
        self.assertEqual([call[:2] for call in calls], [("GET", "/api/v1/server")])

    def test_alias_input_only_splits_lf_and_crlf(self):
        aliases, error = views._publisher_aliases_from_post({
            "publisher_aliases": "good/alias\r\nOther/Key"
        })
        self.assertIsNone(error)
        self.assertEqual(aliases, ["good/alias", "Other/Key"])

        for raw in ("good/alias\rbad/alias", "good/alias\x85bad/alias"):
            with self.subTest(raw=raw):
                aliases, error = views._publisher_aliases_from_post({"publisher_aliases": raw})
                self.assertIsNone(aliases)
                self.assertEqual(error, views.INVALID_PUBLISHER_ALIAS_ERROR)

    def test_alias_count_is_limited(self):
        aliases = "\n".join(f"group/stream{number}" for number in range(21))
        fake, calls = _api({("GET", "/api/v1/server"): (200, self.ENABLED)})
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {
                "publisher": "live_ok", "player": "play_ok", "publisher_aliases": aliases,
            })

        self.assertContains(response, "up to 20 publisher aliases")
        self.assertEqual([call[:2] for call in calls], [("GET", "/api/v1/server")])

        oversized, error = views._publisher_aliases_from_post({
            "publisher_aliases": "x" * (views.PUBLISHER_ALIAS_INPUT_MAX_LENGTH + 1),
        })
        self.assertIsNone(oversized)
        self.assertEqual(error, "You can add up to 20 publisher aliases at once.")

        longest = [f"{number:02d}/" + "x" * 253 for number in range(20)]
        raw = "\r\n".join(longest)
        self.assertEqual(len(raw), 20 * 256 + 19 * 2)
        parsed, error = views._publisher_aliases_from_post({"publisher_aliases": raw})
        self.assertIsNone(error)
        self.assertEqual(len(parsed), 20)

    def test_normal_slash_publisher_key_is_still_rejected(self):
        with patch("streams.views.call_api") as api:
            response = Client().post("/en/create-stream/", {
                "publisher": "srt-handy/live_123456", "player": "play_ok",
            })

        self.assertContains(response, views.INVALID_PUBLISHER_KEY_ERROR)
        api.assert_not_called()

    def test_new_alias_texts_are_translated_in_both_catalogs(self):
        msgids = (
            views.INVALID_PUBLISHER_ALIAS_ERROR,
            views.PUBLISHER_ALIAS_CONFLICT_ERROR,
            views.PUBLISHER_ALIASES_DISABLED_ERROR,
            views.PUBLISHER_ALIASES_DISABLED_STATUS,
            "You can add up to 20 publisher aliases at once.",
            "Publisher aliases must be unique.",
            "Failed to add publisher alias.",
            "Failed to delete publisher alias.",
            "Legacy publisher aliases (optional)",
            "One alias per line, up to 20. Use non-empty path segments with letters, numbers, underscores, hyphens or dots. Maximum 256 characters per alias; dot segments, consecutive dots, percent encoding, backslashes, whitespace and wildcards are not allowed.",
            "Legacy publisher aliases",
            "Failed to load publisher aliases.",
            "Alias hint",
            "Created",
            "No publisher aliases found",
            "Add publisher alias",
            "Use non-empty path segments with letters, numbers, underscores, hyphens or dots. Maximum 256 characters; dot segments, consecutive dots, percent encoding, backslashes, whitespace and wildcards are not allowed.",
        )
        root = Path(views.__file__).resolve().parent.parent
        for language in ("de", "en"):
            catalog = (root / "locale" / language / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
            for msgid in msgids:
                with self.subTest(language=language, msgid=msgid):
                    self.assertRegex(catalog, f'msgid "{re.escape(msgid)}"\nmsgstr "[^"]+"')


@override_settings(
    REQUIRE_LOGIN=False,
    LANGUAGE_CODE="en",
    SLS_DOMAIN_IP="stream.example",
    SLS_STATS_DOMAIN_IP="stats.example",
    SLS_STATS_PUBLIC_DOMAIN_IP="",
    SLS_STATS_PORT=8080,
    SLS_STATS_SCHEME="https",
    SRT_PUBLISH_PORT=4001,
    SRT_PLAYER_PORT=4000,
    SRTLA_PUBLISH_PORT=5000,
)
class LegacyStatsCompatibilityTests(TestCase):
    def _server(self, stats=None, alias_enabled=False):
        capabilities = {}
        if alias_enabled:
            capabilities["legacy_publisher_aliases"] = {"supported": True, "enabled": True}
        if stats is not None:
            capabilities["legacy_stats"] = stats
        return {"capabilities": capabilities}

    def test_legacy_stats_capability_parses_supported_modes_only(self):
        cases = (
            ({"supported": True, "enabled": True, "mode": "legacy_sls_1_5"}, "legacy_sls_1_5"),
            ({"supported": True, "enabled": True, "mode": "legacy_sls_1_0"}, "legacy_sls_1_0"),
            ({"supported": True, "enabled": False, "mode": "legacy_sls_1_5"}, "disabled"),
            ({"supported": False, "enabled": True, "mode": "legacy_sls_1_5"}, "disabled"),
            ({"supported": True, "enabled": True, "mode": "unknown"}, "disabled"),
            ({"supported": True, "enabled": True}, "disabled"),
            (None, "disabled"),
        )
        for stats, expected in cases:
            with self.subTest(stats=stats):
                payload = self._server(stats=stats)
                with patch("streams.views.call_api", return_value=(200, payload)) as api:
                    self.assertEqual(views._server_capabilities(), (False, False, expected))
                api.assert_called_once_with("GET", "/api/v1/server")

    def test_disabled_and_old_backends_hide_legacy_stats_urls_but_keep_modern(self):
        fake, calls = _api({
            ("GET", "/api/v1/streams"): (200, [STREAM]),
            ("GET", "/api/v1/server"): (200, self._server(
                stats={"supported": True, "enabled": False, "mode": "disabled"}
            )),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        self.assertContains(response, "https://stats.example:8080/stats?key=")
        self.assertContains(response, "Recommended for new installations.")
        self.assertNotContains(response, "Legacy stats URLs")
        self.assertNotContains(response, "Legacy SLS")
        self.assertFalse(any("publisher-aliases" in call[1] for call in calls))

        with patch("streams.views.call_api", side_effect=_api({
            ("GET", "/api/v1/streams"): (200, [STREAM]),
            ("GET", "/api/v1/server"): (404, {}),
        })[0]):
            response = Client().get("/en/")
        self.assertNotContains(response, "Legacy stats URLs")
        self.assertContains(response, "Recommended for new installations.")

    def test_failed_create_without_aliases_keeps_the_alias_field(self):
        fake, _calls = _api({
            ("POST", "/api/v1/streams"): (409, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {
                "publisher": "pub", "player": "play", "publisher_aliases": "",
            })

        self.assertContains(response, "Publisher key already exists")
        self.assertContains(response, 'name="publisher_aliases"')

    def test_legacy_sls_1_5_index_shows_player_and_legacy_urls(self):
        slash_stream = dict(STREAM, id=8, publisher_key="pub2", player_keys=["srt-handy/play_123456"])
        fake, _calls = _api({
            ("GET", "/api/v1/streams"): (200, [STREAM, slash_stream]),
            ("GET", "/api/v1/server"): (200, self._server(
                stats={"supported": True, "enabled": True, "mode": "legacy_sls_1_5"}
            )),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        self.assertContains(response, "https://stats.example:8080/stats?key=")
        self.assertContains(response, "https://stats.example:8080/stats/play")
        self.assertContains(response, "https://stats.example:8080/stats/play?legacy=1")
        self.assertContains(response, "https://stats.example:8080/stats/srt-handy/play_123456")
        self.assertContains(response, "https://stats.example:8080/stats/srt-handy/play_123456?legacy=1")
        self.assertContains(response, "Legacy SLS 1.5.2 Stats URL")
        self.assertContains(response, "Legacy SLS Stats URL (legacy=1)")
        self.assertNotContains(response, "https://stats.example:8080/stats/pub")

    def test_legacy_sls_1_0_index_shows_publisher_url(self):
        fake, _calls = _api({
            ("GET", "/api/v1/streams"): (200, [STREAM]),
            ("GET", "/api/v1/server"): (200, self._server(
                stats={"supported": True, "enabled": True, "mode": "legacy_sls_1_0"}
            )),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        self.assertContains(response, "https://stats.example:8080/stats/pub")
        self.assertContains(response, "Legacy SLS 1.0.1 Stats URL")
        self.assertNotContains(response, "https://stats.example:8080/stats/play")
        self.assertContains(response, "https://stats.example:8080/stats?key=")

    def test_index_fetches_all_aliases_once_without_per_stream_requests(self):
        second = dict(STREAM, id=8, publisher_key="pub2", player_keys=["play2"])
        fake, calls = _api({
            ("GET", "/api/v1/streams"): (200, [STREAM, second]),
            ("GET", "/api/v1/server"): (200, self._server(alias_enabled=True)),
            ("GET", "/api/v1/publisher-aliases"): (200, [
                {"stream_id": 7, "id": 11, "alias_hint": "demo…one1", "created_at": "2026-12-27T10:00:00Z"},
                {"stream_id": 8, "id": 12, "alias_hint": "demo…two2", "created_at": "2026-12-27T10:00:01Z"},
            ]),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        self.assertContains(response, "demo…one1")
        self.assertContains(response, "demo…two2")
        self.assertContains(response, 'action="/en/delete-publisher-alias/7/11/"')
        self.assertContains(response, 'action="/en/delete-publisher-alias/8/12/"')
        self.assertEqual(calls, [
            ("GET", "/api/v1/streams", None),
            ("GET", "/api/v1/server", None),
            ("GET", "/api/v1/publisher-aliases", None),
        ])
        self.assertFalse(any("/streams/7/publisher-aliases" in call[1] for call in calls))

    def test_all_alias_request_failure_is_shown_once_per_stream(self):
        second = dict(STREAM, id=8, publisher_key="pub2", player_keys=["play2"])
        fake, _calls = _api({
            ("GET", "/api/v1/streams"): (200, [STREAM, second]),
            ("GET", "/api/v1/server"): (200, self._server(alias_enabled=True)),
            ("GET", "/api/v1/publisher-aliases"): (500, {}),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        content = response.content.decode()
        self.assertEqual(content.count("Failed to load publisher aliases."), 2)

    def test_stats_key_page_shows_mode_specific_legacy_urls_after_create(self):
        created = {"id": 3, "publisher_key": "live_ok", "stats_key": "sts_secret", "player_keys": ["play_ok"]}
        fake, calls = _api({
            ("GET", "/api/v1/server"): (200, self._server(
                stats={"supported": True, "enabled": True, "mode": "legacy_sls_1_5"}
            )),
            ("POST", "/api/v1/streams"): (201, created),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/create-stream/", {
                "publisher": "live_ok", "player": "play_ok", "description": "Cam 1",
            })

        self.assertContains(response, "stats?key=sts_secret")
        self.assertContains(response, "Recommended for new installations.")
        self.assertContains(response, "https://stats.example:8080/stats/play_ok")
        self.assertContains(response, "https://stats.example:8080/stats/play_ok?legacy=1")
        self.assertContains(response, "Legacy SLS 1.5.2 Stats URL")
        self.assertContains(response, "Legacy SLS Stats URL (legacy=1)")
        self.assertEqual(calls[0][:2], ("POST", "/api/v1/streams"))
        self.assertEqual(calls[1], ("GET", "/api/v1/server", None))

    def test_rotate_stats_key_shows_legacy_sls_1_0_publisher_url(self):
        fake, calls = _api({
            ("POST", "/api/v1/streams/7/rotate-stats-key"): (200, {"id": 7, "stats_key": "sts_new"}),
            ("GET", "/api/v1/streams/7"): (200, STREAM),
            ("GET", "/api/v1/server"): (200, self._server(
                stats={"supported": True, "enabled": True, "mode": "legacy_sls_1_0"}
            )),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().post("/en/rotate-stats-key/7/")

        self.assertContains(response, "stats?key=sts_new")
        self.assertContains(response, "https://stats.example:8080/stats/pub")
        self.assertContains(response, "Legacy SLS 1.0.1 Stats URL")
        self.assertNotContains(response, "https://stats.example:8080/stats/play")
        self.assertEqual(calls[-1][:2], ("GET", "/api/v1/server"))

    def test_legacy_stats_texts_are_translated_in_both_catalogs(self):
        msgids = (
            "Legacy SLS 1.5.2 Stats URL",
            "Legacy SLS Stats URL (legacy=1)",
            "Legacy SLS 1.0.1 Stats URL",
            "Recommended for new installations.",
            "Legacy stats URLs",
        )
        root = Path(views.__file__).resolve().parent.parent
        for language in ("de", "en"):
            catalog = (root / "locale" / language / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
            for msgid in msgids:
                with self.subTest(language=language, msgid=msgid):
                    self.assertRegex(catalog, f'msgid "{re.escape(msgid)}"\nmsgstr "[^"]+"')

    def test_alias_rejects_extra_legacy_characters(self):
        for alias in ("example.com:8080/feed", "live/feed~1", "live/feed:1", "live/feed+1"):
            with self.subTest(alias=alias):
                self.assertFalse(views._is_valid_publisher_alias(alias))

    def test_legacy_stats_urls_suppress_ids_clients_would_normalize_or_encode(self):
        stream = dict(
            STREAM,
            id=9,
            publisher_key=".",
            player_keys=[".", "..", "a//b", "bad key", "a%2Fb", "ok/path"],
        )
        fake, _calls = _api({
            ("GET", "/api/v1/streams"): (200, [stream]),
            ("GET", "/api/v1/server"): (200, self._server(
                stats={"supported": True, "enabled": True, "mode": "legacy_sls_1_5"}
            )),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")

        self.assertContains(response, "https://stats.example:8080/stats?key=")
        self.assertContains(response, "https://stats.example:8080/stats/ok/path")
        self.assertContains(response, "https://stats.example:8080/stats/ok/path?legacy=1")
        self.assertNotContains(response, "https://stats.example:8080/stats/.")
        self.assertNotContains(response, "https://stats.example:8080/stats/..")
        self.assertNotContains(response, "https://stats.example:8080/stats/a//b")
        self.assertNotContains(response, "https://stats.example:8080/stats/bad")
        self.assertNotContains(response, "https://stats.example:8080/stats/a%2Fb")

    def test_legacy_stats_urls_stay_stable_in_real_http_client_path_processing(self):
        urls = views._legacy_stats_urls(
            ".",
            [".", "..", "ok/path", "bad key", "a%2Fb", "a//b"],
            "legacy_sls_1_5",
            "https://stats.example:8080/stats",
        )
        rendered = [item["url"] for item in urls]
        self.assertEqual(
            rendered,
            [
                "https://stats.example:8080/stats/ok/path",
                "https://stats.example:8080/stats/ok/path?legacy=1",
            ],
        )
        prepared = requests.Request("GET", rendered[0]).prepare().url
        self.assertEqual(urlsplit(prepared).path, "/stats/ok/path")
        self.assertEqual(urlsplit(prepared).query, "")
        # An actual HTTP client normalizes a single-dot path away, proving why
        # such ids must not produce a copied legacy URL.
        normalized = requests.Request(
            "GET", "https://stats.example:8080/stats/.?legacy=1"
        ).prepare().url
        self.assertEqual(urlsplit(normalized).path, "/stats/")
        self.assertEqual(views._legacy_stats_urls(
            ".", [], "legacy_sls_1_0", "https://stats.example:8080/stats"
        ), [])

    def test_legacy_stats_urls_suppress_unsafe_publisher_in_1_0_mode(self):
        fake, _calls = _api({
            ("GET", "/api/v1/streams"): (200, [dict(STREAM, publisher_key=".")]),
            ("GET", "/api/v1/server"): (200, self._server(
                stats={"supported": True, "enabled": True, "mode": "legacy_sls_1_0"}
            )),
        })
        with patch("streams.views.call_api", side_effect=fake):
            response = Client().get("/en/")
        self.assertContains(response, "https://stats.example:8080/stats?key=")
        self.assertNotContains(response, "https://stats.example:8080/stats/.")
        self.assertNotContains(response, "Legacy SLS 1.0.1 Stats URL")
