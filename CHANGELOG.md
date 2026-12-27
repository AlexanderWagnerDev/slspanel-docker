# Changelog

Notable changes to SLSPanel. Releases up to 0.0.21 are also described on the
[releases page](https://github.com/AlexanderWagnerDev/slspanel-docker/releases).

## 0.1.1 - 2026-12-27

### Added

- Path-based publisher ids of the old SRT Live Server (for example `live/stream1`)
  can be added to a stream, listed and deleted as legacy publisher aliases.
- Legacy statistics URLs next to the recommended ones.
- Both appear only when sls-srtla v0.1.5 or later reports the matching option as
  enabled (`[compatibility]`, off by default). Older servers keep working.

### Fixed

- Imported player keys that contain slashes are displayed, linked and deleted
  correctly.
- Player keys no longer appear in the log when a player API request fails.

## 0.1.0 - 2026-12-26

### Breaking changes

- The panel now uses the [sls-srtla](https://github.com/AlexanderWagnerDev/sls-srtla)
  v0.1.0 REST API (`/api/v1`). It no longer works with the classic SRT Live Server
  or its endpoints (`/api/stream-ids`, `/stats/{player}`).
- The default sls-srtla port changed from `8789` to `8080`, for `SLS_API_URL` and
  `SLS_STATS_PORT`.

### Added

- Each stream has its own stats key. It is shown once after the stream is created
  and can be replaced with **New Stats Key**.
- Statistics URLs for the NOALBS `SrtLiveServer` and `OpenIRL` server types.
- Live statistics show the number of players and the SRTLA links.
- Both key forms list the allowed characters and check them in the browser
  ([#102](https://github.com/AlexanderWagnerDev/slspanel-docker/issues/102)).

### Changed

- A rejected key now says whether the publisher or the player key is invalid and
  which characters are allowed. The validation rules are unchanged.
- Player descriptions no longer exist; the description belongs to the stream.
- Django updated to 6.1.4 and gunicorn to 27.0.1.

### Upgrade notes

- Run sls-srtla v0.1.0 or later before upgrading the panel.
- Set `SLS_API_KEY` to an sls-srtla API key (`ak_…`) with `write` permission;
  deleting streams needs `admin`.
- Check `SLS_API_URL` and `SLS_STATS_PORT` if you relied on port `8789`.

## 0.0.21 - 2026-11-07

Security and runtime hardening. See the
[release notes](https://github.com/AlexanderWagnerDev/slspanel-docker/releases/tag/v0.0.21).
