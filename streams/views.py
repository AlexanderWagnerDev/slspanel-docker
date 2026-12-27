import logging
import re
import secrets
from functools import wraps
from urllib.parse import quote

import requests
from django.conf import settings
from django.contrib.auth import authenticate, login
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST, require_http_methods

API_URL = (settings.SLS_API_URL if hasattr(settings, 'SLS_API_URL') else 'http://localhost:8080').rstrip('/')
API_KEY = settings.SLS_API_KEY if hasattr(settings, 'SLS_API_KEY') else ''

logger = logging.getLogger(__name__)

# sls-srtla REST API (https://github.com/AlexanderWagnerDev/sls-srtla, docs/API.md).
API_STREAMS_ENDPOINT = '/api/v1/streams'
API_STATS_ENDPOINT = '/api/v1/stats'
API_SERVER_ENDPOINT = '/api/v1/server'
API_PUBLISHER_ALIASES_ENDPOINT = '/api/v1/publisher-aliases'
INDEX_ROUTE = 'streams:index'
LOGIN_ROUTE = 'streams:login'
CREATE_STREAM_TEMPLATE = 'create_stream.html'
ADD_PLAYER_TEMPLATE = 'add_player.html'
STATS_KEY_TEMPLATE = 'stats_key.html'
# Translated where it is shown; the .po files carry the msgid.
API_ERROR = "API error"
INVALID_PUBLISHER_KEY_ERROR = (
    "Invalid publisher key. Use 1–200 characters containing only letters, numbers, "
    "underscores, hyphens or dots. Slashes and consecutive dots are not allowed."
)
INVALID_PLAYER_KEY_ERROR = (
    "Invalid player key. Use 1–200 characters containing only letters, numbers, "
    "underscores, hyphens or dots. Slashes and consecutive dots are not allowed."
)
INVALID_PUBLISHER_ALIAS_ERROR = (
    "Invalid publisher alias. Use 1–256 characters in non-empty path segments containing "
    "only letters, numbers, underscores, hyphens or dots. Dot segments, consecutive dots, percent encoding, "
    "backslashes, whitespace and wildcards are not allowed."
)
PUBLISHER_ALIAS_CONFLICT_ERROR = "Publisher key or alias already exists or conflicts with another key."
PUBLISHER_ALIASES_DISABLED_ERROR = "Legacy publisher aliases are not supported or enabled on this server."
PUBLISHER_ALIASES_DISABLED_STATUS = (
    "Legacy publisher aliases are supported by the server but disabled in its configuration."
)
MAX_PUBLISHER_ALIASES = 20
# Browser textarea line endings arrive as CRLF: allow two bytes per separator.
PUBLISHER_ALIAS_INPUT_MAX_LENGTH = MAX_PUBLISHER_ALIASES * (256 + 2)

# Keys created through the panel are restricted to a conservative character set.
STREAM_KEY_RE = re.compile(r'[A-Za-z0-9_.-]{1,200}')
# Keys that already exist on the server (e.g. imported from an SLS streams.db) follow
# the server's own rule: one token of at most 256 characters, no whitespace, no `/`,
# and none of the characters SRT reserves inside a stream id.
SERVER_KEY_RE = re.compile(r'[^\s/,#?&\\]{1,256}')
# Only allow API endpoints below the fixed /api/v1/ root and reject traversal sequences.
API_ENDPOINT_RE = re.compile(r'/api/v1/[A-Za-z0-9_./%~-]*')


def conditional_login_required(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if getattr(settings, 'REQUIRE_LOGIN', True):
            if not request.user.is_authenticated:
                return redirect(LOGIN_ROUTE)
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def _is_valid_stream_key(key):
    return (
        isinstance(key, str)
        and bool(STREAM_KEY_RE.fullmatch(key))
        and '..' not in key
    )


def _is_server_key(key):
    return (
        isinstance(key, str)
        and bool(SERVER_KEY_RE.fullmatch(key))
        and '..' not in key
    )


def _is_server_player_key(key):
    return (
        isinstance(key, str)
        and len(key) <= 256
        and ('/' not in key or all(segment != '.' for segment in key.split('/')))
        and all(_is_server_key(segment) for segment in key.split('/'))
    )


PUBLISHER_ALIAS_SEGMENT_RE = re.compile(r'[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*')


def _is_valid_publisher_alias(alias):
    return (
        isinstance(alias, str)
        and 1 <= len(alias) <= 256
        and '/' in alias
        and all(
            PUBLISHER_ALIAS_SEGMENT_RE.fullmatch(segment)
            for segment in alias.split('/')
        )
    )


def _is_safe_endpoint(endpoint):
    if not isinstance(endpoint, str) or not API_ENDPOINT_RE.fullmatch(endpoint):
        return False
    return '..' not in endpoint and '//' not in endpoint


def _send_preserving_encoded_path(method, url, data, headers):
    # Requests decodes %2E during URL preparation; override after preparing so
    # a single-dot player key reaches the individual-player route unchanged.
    prepared = requests.Request(
        method, "http://localhost/", json=data, headers=headers
    ).prepare()
    prepared.url = url
    with requests.Session() as session:
        return session.send(prepared, timeout=5)


def _redact_player_key(text):
    return re.sub(r"(/players/)[^\s?]+", r"\1<key>", text)


def call_api(method, endpoint, data=None):
    if not _is_safe_endpoint(endpoint):
        return None, "Invalid endpoint"
    headers = {
        'Authorization': f'Bearer {API_KEY}'
    }
    url = f"{API_URL}{endpoint}"
    try:
        if "/players/%2E" in endpoint:
            response = _send_preserving_encoded_path(method, url, data, headers)
        elif method == 'GET':
            response = requests.get(url, headers=headers, timeout=5)
        elif method == 'POST':
            response = requests.post(url, json=data, headers=headers, timeout=5)
        elif method == 'PUT':
            response = requests.put(url, json=data, headers=headers, timeout=5)
        elif method == 'DELETE':
            response = requests.delete(url, headers=headers, timeout=5)
        else:
            return None, "Unsupported method"
        return response.status_code, response.json() if response.content else {}
    except (requests.RequestException, ValueError) as error:
        # The endpoint can end in a player key, and the exception text repeats it.
        logger.warning(
            "SLS API request failed for %s: %s",
            _redact_player_key(f"{method} {endpoint}"),
            _redact_player_key(f"{type(error).__name__}: {error}"),
        )
        return None, {}


def _ok(code):
    return code is not None and 200 <= code < 300


def _fetch_streams():
    """Every stream definition of the server, or None when the API is unreachable."""
    code, res = call_api('GET', API_STREAMS_ENDPOINT)
    if not _ok(code) or not isinstance(res, list):
        return None
    return [entry for entry in res if isinstance(entry, dict) and isinstance(entry.get("id"), int)]


def _fetch_stream(stream_id):
    """One stream definition; None when it cannot be read."""
    code, res = call_api('GET', f'{API_STREAMS_ENDPOINT}/{int(stream_id)}')
    if not _ok(code) or not isinstance(res, dict):
        return None
    return res


def _server_capabilities():
    """Read both restart-level capability groups with one server request."""
    code, res = call_api('GET', API_SERVER_ENDPOINT)
    aliases_supported = False
    aliases_enabled = False
    legacy_stats_mode = 'disabled'
    if not _ok(code) or not isinstance(res, dict):
        return aliases_supported, aliases_enabled, legacy_stats_mode
    capabilities = res.get("capabilities")
    if not isinstance(capabilities, dict):
        return aliases_supported, aliases_enabled, legacy_stats_mode
    capability = capabilities.get("legacy_publisher_aliases")
    if (
        isinstance(capability, dict)
        and type(capability.get("supported")) is bool
        and type(capability.get("enabled")) is bool
    ):
        aliases_supported = capability["supported"]
        aliases_enabled = aliases_supported and capability["enabled"]
    legacy = capabilities.get("legacy_stats")
    if (
        isinstance(legacy, dict)
        and legacy.get("supported") is True
        and legacy.get("enabled") is True
        and legacy.get("mode") in ('legacy_sls_1_5', 'legacy_sls_1_0')
    ):
        legacy_stats_mode = legacy["mode"]
    return aliases_supported, aliases_enabled, legacy_stats_mode


def _legacy_alias_capability():
    supported, enabled, _mode = _server_capabilities()
    return supported, enabled


def _legacy_stats_mode():
    _supported, _enabled, mode = _server_capabilities()
    return mode


def _fetch_all_publisher_aliases():
    """Fetch every active stream's aliases in one shared API request."""
    code, res = call_api('GET', API_PUBLISHER_ALIASES_ENDPOINT)
    if not _ok(code) or not isinstance(res, list):
        return None
    grouped = {}
    for alias in res:
        if not isinstance(alias, dict) or type(alias.get("id")) is not int:
            continue
        stream_id = alias.get("stream_id")
        if type(stream_id) is not int:
            continue
        grouped.setdefault(stream_id, []).append({
            "id": alias["id"],
            "alias_hint": alias.get("alias_hint") or "",
            "created_at": alias.get("created_at") or "",
        })
    return grouped


LEGACY_STATS_PATH_SAFE = "/-._~!$'()*+;=:@"


def _is_safe_legacy_stats_id(value):
    """Whether a stream key can be used unchanged as a legacy SLS path id.

    The backend decodes the legacy path once and rejects unsafe ids, while
    HTTP clients normalize dot segments. Keep emitted URLs literal: suppress
    an id that would need encoding or normalization instead of emitting a
    surprising URL.
    """
    if not isinstance(value, str) or not value:
        return False
    try:
        if len(value.encode("utf-8")) > 256:
            return False
    except UnicodeEncodeError:
        return False
    if any(segment in ("", ".", "..") for segment in value.split("/")):
        return False
    return quote(value, safe=LEGACY_STATS_PATH_SAFE) == value


def _legacy_stats_path(value):
    if not _is_safe_legacy_stats_id(value):
        return None
    # Slashes stay literal; ids needing encoding are suppressed above, so this
    # returns the input unchanged.
    return quote(value, safe=LEGACY_STATS_PATH_SAFE)


def _legacy_stats_urls(publisher_key, player_keys, mode, base=None):
    if mode not in ('legacy_sls_1_5', 'legacy_sls_1_0'):
        return []
    base = base or _stats_base_url()
    if mode == 'legacy_sls_1_5':
        present = [key for key in player_keys if isinstance(key, str) and key]
        if present:
            ids = [key for key in present if _is_safe_legacy_stats_id(key)]
        elif _is_safe_legacy_stats_id(publisher_key):
            ids = [publisher_key]
        else:
            ids = []
        urls = []
        for player_id in ids:
            path = _legacy_stats_path(player_id)
            if path is None:
                continue
            url = f"{base}/{path}"
            urls.append({
                'label': _("Legacy SLS 1.5.2 Stats URL"),
                'url': url,
            })
            urls.append({
                'label': _("Legacy SLS Stats URL (legacy=1)"),
                'url': f"{url}?legacy=1",
            })
        return urls
    if _is_safe_legacy_stats_id(publisher_key):
        path = _legacy_stats_path(publisher_key)
        if path is not None:
            return [{
                'label': _("Legacy SLS 1.0.1 Stats URL"),
                'url': f"{base}/{path}",
            }]
    return []


def _player_keys(stream):
    keys = stream.get("player_keys")
    if not isinstance(keys, list):
        return []
    return [k for k in keys if isinstance(k, str) and k]


def _stream_view(stream):
    """Map a sls-srtla stream to the shape the templates render."""
    description = stream.get("description") or stream.get("name") or ""
    return {
        "id": stream["id"],
        "publisher": stream.get("publisher_key") or "",
        "name": stream.get("name") or "",
        "description": description,
        "main_description": description,
        "player": [
            {"key": key, "url_key": quote(key, safe='')} for key in _player_keys(stream)
        ],
        "state": stream.get("state") or "",
        "players": stream.get("players") or 0,
        "stats_key_hint": stream.get("stats_key_hint") or "",
    }


def _stats_base_url():
    scheme = getattr(settings, 'SLS_STATS_SCHEME', 'http')
    host = (
        getattr(settings, 'SLS_STATS_PUBLIC_DOMAIN_IP', '')
        or getattr(settings, 'SLS_STATS_DOMAIN_IP', '')
        or settings.SLS_DOMAIN_IP
    )
    return f"{scheme}://{host}:{settings.SLS_STATS_PORT}/stats"


def _player_api_endpoint(stream_id, player_key):
    encoded_key = '%2E' if player_key == '.' else quote(player_key, safe='')
    return f'{API_STREAMS_ENDPOINT}/{int(stream_id)}/players/{encoded_key}'


def _render_stats_key(request, stream_id, publisher_key, stats_key, created, player_keys=None):
    base = _stats_base_url()
    stats_url = f"{base}?key={quote(stats_key, safe='')}"
    legacy_stats_mode = _legacy_stats_mode()
    return render(request, STATS_KEY_TEMPLATE, {
        'created': created,
        'stream_id': stream_id,
        'publisher_key': publisher_key,
        'stats_key': stats_key,
        'stats_url': stats_url,
        'stats_url_sls': f"{stats_url}&slsstats",
        'stats_url_openirl': f"{stats_url}&openirlstats",
        'legacy_stats_mode': legacy_stats_mode,
        'legacy_stats_urls': _legacy_stats_urls(
            publisher_key, player_keys or [], legacy_stats_mode, base
        ),
    })


@require_http_methods(["GET", "POST"])
def login_view(request):
    error = None
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            return redirect(INDEX_ROUTE)
        else:
            error = _("Invalid credentials")
    return render(request, 'login.html', {'error': error})


@require_GET
def logout_view(request):
    request.session.flush()
    return redirect(LOGIN_ROUTE)


def _render_index(request, alias_error=None, alias_error_stream_id=None):
    entries = _fetch_streams()
    api_error = entries is None
    aliases_supported, aliases_enabled, legacy_stats_mode = _server_capabilities()
    streams = [_stream_view(entry) for entry in entries or []]
    base_url = _stats_base_url()
    aliases_by_stream = None
    if aliases_enabled:
        aliases_by_stream = _fetch_all_publisher_aliases()

    for s in streams:
        s["main_player"] = s["player"][0]["key"] if s["player"] else None
        if aliases_enabled:
            aliases = None if aliases_by_stream is None else aliases_by_stream.get(s["id"], [])
            s["publisher_aliases"] = aliases or []
            s["publisher_aliases_error"] = aliases is None
        s["legacy_stats_urls"] = _legacy_stats_urls(
            s["publisher"], [p["key"] for p in s["player"]], legacy_stats_mode, base_url
        )

    context = {
        'streams': streams,
        'api_error': api_error,
        'legacy_aliases_supported': aliases_supported,
        'legacy_aliases_enabled': aliases_enabled,
        'legacy_aliases_disabled_status': _(PUBLISHER_ALIASES_DISABLED_STATUS),
        'legacy_stats_mode': legacy_stats_mode,
        'alias_error': alias_error,
        'alias_error_stream_id': alias_error_stream_id,
        'srt_publish_port': settings.SRT_PUBLISH_PORT,
        'srt_player_port': settings.SRT_PLAYER_PORT,
        'srtla_publish_port': settings.SRTLA_PUBLISH_PORT,
        'sls_domain_ip': settings.SLS_DOMAIN_IP,
        'stats_base_url': base_url,
    }
    return render(request, 'index.html', context)


@require_GET
@conditional_login_required
def index(request):
    return _render_index(request)


@require_GET
@conditional_login_required
def streams_status_json(request):
    entries = _fetch_streams()
    if entries is None:
        return JsonResponse(
            {
                "streams": [],
                "error": "Failed to fetch streams from the SLS API.",
                "status": "error",
            },
            status=502,
        )
    streams = []
    for entry in entries:
        view = _stream_view(entry)
        streams.append({
            "id": view["id"],
            "publisher": view["publisher"],
            "player": [p["key"] for p in view["player"]],
            "description": view["description"],
            "state": view["state"],
        })
    return JsonResponse({"streams": streams})


@require_GET
@conditional_login_required
def sls_stats(request, publisher_key):
    """Proxy the stream's `stats.v1` statistics; the API key stays on the server."""
    if not _is_server_key(publisher_key):
        return JsonResponse({"error": "Invalid publisher key", "status": "error"}, status=400)

    code, data = call_api('GET', f"{API_STATS_ENDPOINT}/{quote(publisher_key, safe='')}")
    if code is None:
        return JsonResponse({"error": "Failed to fetch stats", "status": "error"}, status=500)
    if code == 404:
        return JsonResponse({"error": "Unknown stream", "status": "error"}, status=404)
    if not _ok(code) or not isinstance(data, dict):
        return JsonResponse({"error": "Invalid stats response", "status": "error"}, status=502)
    return JsonResponse(data)


def _publisher_aliases_from_post(post):
    raw_aliases = post.get("publisher_aliases", "") or ""
    if not isinstance(raw_aliases, str) or len(raw_aliases) > PUBLISHER_ALIAS_INPUT_MAX_LENGTH:
        return None, _("You can add up to 20 publisher aliases at once.")
    aliases = []
    for alias in raw_aliases.split('\n'):
        if alias.endswith('\r'):
            alias = alias[:-1]
        if alias:
            aliases.append(alias)
    if len(aliases) > MAX_PUBLISHER_ALIASES:
        return None, _("You can add up to 20 publisher aliases at once.")
    if any(not _is_valid_publisher_alias(alias) for alias in aliases):
        return None, _(INVALID_PUBLISHER_ALIAS_ERROR)
    if len(set(aliases)) != len(aliases):
        return None, _("Publisher aliases must be unique.")
    return aliases, None


def _new_stream_payload(post):
    """The POST /api/v1/streams body for the create form, or an error message."""
    publisher_key = post.get("publisher") or 'live_' + secrets.token_hex(16)
    player_key = post.get("player") or 'play_' + secrets.token_hex(16)
    if not _is_valid_stream_key(publisher_key):
        return None, _(INVALID_PUBLISHER_KEY_ERROR)
    if not _is_valid_stream_key(player_key):
        return None, _(INVALID_PLAYER_KEY_ERROR)
    if publisher_key == player_key:
        return None, _("Publisher and player key must differ")
    data = {"publisher_key": publisher_key, "player_keys": [player_key]}
    description = post.get("description", "").strip()
    if description:
        data["name"] = description
        data["description"] = description
    return data, None


def _render_create_stream(request, error=None, data=None, capability=None):
    alias_text = request.POST.get("publisher_aliases", "") if request.method == "POST" else ""
    if capability is None and (request.method != "POST" or alias_text):
        capability = _legacy_alias_capability()
    elif capability is None:
        # A submitted but empty field was on the form, so keep it there.
        shown = "publisher_aliases" in request.POST
        capability = (shown, shown)
    supported, enabled = capability
    return render(request, CREATE_STREAM_TEMPLATE, {
        'error': error,
        'data': data,
        'legacy_aliases_supported': supported,
        'legacy_aliases_enabled': enabled,
        'legacy_aliases_disabled_status': _(PUBLISHER_ALIASES_DISABLED_STATUS),
        'publisher_aliases_text': alias_text,
        'publisher_alias_input_maxlength': PUBLISHER_ALIAS_INPUT_MAX_LENGTH,
    })


@require_http_methods(["GET", "POST"])
@conditional_login_required
def create_stream(request):
    if request.method != "POST":
        return _render_create_stream(request)

    data, error = _new_stream_payload(request.POST)
    if error:
        return _render_create_stream(request, error)
    aliases, error = _publisher_aliases_from_post(request.POST)
    if error:
        return _render_create_stream(request, error, data)

    capability = None
    if aliases:
        supported, enabled = _legacy_alias_capability()
        capability = (supported, enabled)
        if not enabled:
            return _render_create_stream(
                request, _(PUBLISHER_ALIASES_DISABLED_ERROR), data, capability
            )
        data["publisher_aliases"] = aliases

    code, payload = call_api('POST', API_STREAMS_ENDPOINT, data)
    if _ok(code) and isinstance(payload, dict) and payload.get("stats_key"):
        return _render_stats_key(
            request,
            payload.get("id"),
            payload.get("publisher_key") or data["publisher_key"],
            payload["stats_key"],
            created=True,
            player_keys=data.get("player_keys") or payload.get("player_keys") or [],
        )
    if _ok(code):
        return redirect(INDEX_ROUTE)
    if code == 409:
        error = _(PUBLISHER_ALIAS_CONFLICT_ERROR) if aliases else _("Publisher key already exists")
    else:
        error = _(API_ERROR)
    return _render_create_stream(request, error, data, capability)


@require_http_methods(["GET", "POST"])
@conditional_login_required
def add_player(request):
    source = request.POST if request.method == "POST" else request.GET
    try:
        stream_id = int(source.get("stream_id", ""))
    except (TypeError, ValueError):
        return HttpResponseBadRequest(_("Invalid stream"))

    if request.method == "POST" and 'confirm' in request.POST:
        player_key = request.POST.get("player_key")
        if not _is_valid_stream_key(player_key):
            return HttpResponseBadRequest(_(INVALID_PLAYER_KEY_ERROR))
        stream = _fetch_stream(stream_id)
        if stream is None:
            return render(request, ADD_PLAYER_TEMPLATE, {
                'error': _(API_ERROR),
                'stream_id': stream_id,
                'player_key': player_key,
            })
        if player_key == stream.get("publisher_key"):
            return render(request, ADD_PLAYER_TEMPLATE, {
                'error': _("Publisher and player key must differ"),
                'stream_id': stream_id,
                'publisher_key': stream.get("publisher_key", ""),
                'player_key': player_key,
            })
        code, _payload = call_api(
            'PUT', _player_api_endpoint(stream_id, player_key), {}
        )
        if _ok(code):
            return redirect(INDEX_ROUTE)
        return render(request, ADD_PLAYER_TEMPLATE, {
            'error': _(API_ERROR),
            'stream_id': stream_id,
            'publisher_key': stream.get("publisher_key", ""),
            'player_key': player_key,
        })

    return render(request, ADD_PLAYER_TEMPLATE, {
        'stream_id': stream_id,
        'publisher_key': source.get("publisher_key", ""),
        'player_key': 'play_' + secrets.token_hex(16),
    })


@require_POST
@conditional_login_required
def add_publisher_alias(request, stream_id):
    alias = request.POST.get("alias")
    if not _is_valid_publisher_alias(alias):
        return HttpResponseBadRequest(_(INVALID_PUBLISHER_ALIAS_ERROR))
    supported, enabled = _legacy_alias_capability()
    if not supported or not enabled:
        return HttpResponseBadRequest(_(PUBLISHER_ALIASES_DISABLED_ERROR))

    code, _payload = call_api(
        'POST',
        f'{API_STREAMS_ENDPOINT}/{int(stream_id)}/publisher-aliases',
        {"alias": alias},
    )
    if code == 201:
        return redirect(INDEX_ROUTE)
    error = _(PUBLISHER_ALIAS_CONFLICT_ERROR) if code == 409 else _("Failed to add publisher alias.")
    return _render_index(request, error, stream_id)


@require_POST
@conditional_login_required
def delete_publisher_alias(request, stream_id, alias_id):
    supported, enabled = _legacy_alias_capability()
    if not supported or not enabled:
        return HttpResponseBadRequest(_(PUBLISHER_ALIASES_DISABLED_ERROR))
    code, _payload = call_api(
        'DELETE',
        f'{API_STREAMS_ENDPOINT}/{int(stream_id)}/publisher-aliases/{int(alias_id)}',
    )
    if code == 204 or code == 404:
        return redirect(INDEX_ROUTE)
    return _render_index(request, _("Failed to delete publisher alias."), stream_id)


@require_POST
@conditional_login_required
def delete_stream(request, stream_id):
    code, _payload = call_api('DELETE', f'{API_STREAMS_ENDPOINT}/{int(stream_id)}')
    if code == 403:
        return HttpResponse(
            _("The SLS API key needs the admin permission to delete a stream."), status=502
        )
    if not (_ok(code) or code == 404):
        return HttpResponse(_("Failed to delete stream."), status=502)
    return redirect(INDEX_ROUTE)


@require_POST
@conditional_login_required
def delete_player(request, stream_id, player_key=None):
    if player_key is None:
        player_key = request.POST.get("player_key")
    if not _is_server_player_key(player_key):
        return HttpResponseBadRequest(_("Invalid player key"))

    code, _payload = call_api(
        'DELETE', _player_api_endpoint(stream_id, player_key)
    )
    if not (_ok(code) or code == 404):
        return HttpResponse(_("Failed to delete player."), status=502)
    return redirect(INDEX_ROUTE)


@require_POST
@conditional_login_required
def rotate_stats_key(request, stream_id):
    code, payload = call_api('POST', f'{API_STREAMS_ENDPOINT}/{int(stream_id)}/rotate-stats-key')
    if not _ok(code) or not isinstance(payload, dict) or not payload.get("stats_key"):
        return HttpResponse(_("Failed to create a new stats key."), status=502)
    stream = _fetch_stream(stream_id) or {}
    return _render_stats_key(
        request,
        stream_id,
        stream.get("publisher_key", ""),
        payload["stats_key"],
        created=False,
        player_keys=_player_keys(stream),
    )
