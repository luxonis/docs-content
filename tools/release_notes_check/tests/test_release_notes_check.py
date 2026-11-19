import datetime as dt

import pytest

from tools.release_notes_check import check as rn

NOW = dt.datetime(2026, 11, 17, tzinfo=dt.timezone.utc)


def test_normalize():
    assert rn.normalize("v3.0.0-rc.4") == rn.normalize("3.0.0rc4") == "3rc4"
    assert rn.normalize("2.30.0.0") == rn.normalize("2.30") == "2.30"
    assert rn.normalize("3.12.1") == "3.12.1"
    assert rn.normalize("3.0.0a15") == rn.normalize("v3.0.0-alpha.15")
    assert rn.normalize("3.12.0") != rn.normalize("3.12.1")


def _gh_release(tag, days_ago, **kw):
    published = (NOW - dt.timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")
    return {"tag_name": tag, "published_at": published, "html_url": f"https://x/{tag}",
            "draft": False, "prerelease": False, **kw}


def _http_date(days_ago):
    return (NOW - dt.timedelta(days=days_ago)).strftime("%a, %d %b %Y %H:%M:%S GMT")


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setattr(rn, "REPO_ROOT", tmp_path)

    def write(text):
        (tmp_path / "notes.mdoc").write_text(text)
    return write


def _fake_github(releases, monkeypatch):
    import json
    monkeypatch.setattr(rn, "http", lambda url, method="GET", headers=None: (200, {}, json.dumps(releases).encode()))


def test_github_reports_missing_pending_and_skips(page, monkeypatch):
    page("# Release Notes\n### DepthAI 3.12.0\n### DepthAI 3.0.0rc4\n#### DepthAI 3.11.0\n")
    config = {"grace_days": 3, "product": [{
        "name": "DepthAI v3", "github": "luxonis/depthai-core", "tag": r"^v(3\.\d+\.\d+(?:-rc\.\d+)?)$",
        "page": "notes.mdoc", "heading": r"^#{2,4} DepthAI (3\.\S+)\s*$", "min_version": "3.0.0",
        "ignore": ["3.2.0"],
    }]}
    _fake_github([
        _gh_release("v3.13.0", 1),                     # pending (grace)
        _gh_release("v3.12.1", 6),                     # missing
        _gh_release("v3.12.0", 13),                    # documented
        _gh_release("v3.11.0", 30),                    # documented as ####
        _gh_release("v3.2.0", 300),                    # ignored
        _gh_release("v3.2.0-rc.0", 303, prerelease=True),  # pre-release
        _gh_release("v3.0.0-rc.4", 400),               # documented as 3.0.0rc4
        _gh_release("v2.31.0", 10),                    # other product
        _gh_release("v3.1.0", 5, draft=True),          # draft
    ], monkeypatch)
    missing, pending, errors, lines = rn.check(config, NOW)
    assert [r.version for _, r in missing] == ["3.12.1"]
    assert [r.version for _, r in pending] == ["3.13.0"]
    assert errors == []
    assert any("Missing" in l and "v3.12.1" in l for l in lines)


def test_min_version_excludes_old_releases(page, monkeypatch):
    page("### DepthAI 2.26.0\n")
    config = {"product": [{
        "name": "v2", "github": "x", "tag": r"^v(2\.\d+\.\d+)\.\d+$", "page": "notes.mdoc",
        "heading": r"^#{2,4} DepthAI (2\.\S+)\s*$", "min_version": "2.26.0",
    }]}
    _fake_github([_gh_release("v2.26.0.0", 500), _gh_release("v2.25.1.0", 600)], monkeypatch)
    missing, _, _, _ = rn.check(config, NOW)
    assert missing == []


OAKCTL = {"name": "oakctl", "latest_url": "https://r/version", "page": "notes.mdoc",
          "heading": r"^#{2,4} oakctl v(\d+\.\d+\.\d+\S*)"}


@pytest.mark.parametrize("body,days_ago,expect", [
    (b"0.32.0\n", 5, "documented"),
    (b"0.33.0\n", 5, "missing"),
    (b"0.33.0", 1, "pending"),
])
def test_latest_url(page, monkeypatch, body, days_ago, expect):
    page("### oakctl v0.32.0 (November 12, 2026)\n### agent v0.33.0 (November 12, 2026)\n")
    monkeypatch.setattr(rn, "http", lambda url, method="GET", headers=None:
                        (200, {"Last-Modified": _http_date(days_ago)}, body))
    missing, pending, errors, _ = rn.check({"product": [OAKCTL]}, NOW)
    assert errors == []
    assert (len(missing), len(pending)) == {"documented": (0, 0), "missing": (1, 0), "pending": (0, 1)}[expect]


def test_latest_url_rejects_non_version(page, monkeypatch):
    page("### oakctl v0.32.0\n")
    monkeypatch.setattr(rn, "http", lambda url, method="GET", headers=None: (200, {}, b"<html>oops</html>"))
    missing, _, errors, lines = rn.check({"product": [OAKCTL]}, NOW)
    assert missing == [] and len(errors) == 1
    assert any("could not check" in l for l in lines)


OS = {"name": "Luxonis OS", "probe_url": "https://b/ota-{version}.zip", "page": "notes.mdoc",
      "heading": r"^### (\d+\.\d+\.\d+)\s*$"}


def _fake_bucket(versions: dict, monkeypatch, error_status=None):
    """versions: {version: days_ago} that exist in the bucket."""
    requested = []

    def http(url, method="GET", headers=None):
        assert method == "HEAD"
        version = url.removeprefix("https://b/ota-").removesuffix(".zip")
        requested.append(version)
        if error_status:
            return error_status, {}, b""
        if version in versions:
            return 200, {"Last-Modified": _http_date(versions[version])}, b""
        return 403, {}, b""
    monkeypatch.setattr(rn, "http", http)
    return requested


def test_probe_finds_consecutive_releases(page, monkeypatch):
    page("## Changelog\n### 1.45.0\n### 1.44.0\n")
    # 1.46.0 skipped (never public), then 1.47.0 and a 1.48.1 hotfix.
    requested = _fake_bucket({"1.45.0": 40, "1.47.0": 10, "1.48.1": 1}, monkeypatch)
    missing, pending, errors, lines = rn.check({"product": [OS]}, NOW)
    assert errors == []
    assert [r.version for _, r in missing] == ["1.47.0"]
    assert [r.version for _, r in pending] == ["1.48.1"]
    assert len(requested) == len(set(requested))
    assert any("latest release `1.48.1`" in l for l in lines)


def test_probe_finds_gap_below_newest_documented_release(page, monkeypatch):
    page("### 1.48.0\n### 1.46.0\n")
    _fake_bucket({"1.47.0": 14, "1.48.0": 6}, monkeypatch)
    missing, pending, errors, _ = rn.check({"product": [OS]}, NOW)
    assert [r.version for _, r in missing] == ["1.47.0"]
    assert (pending, errors) == ([], [])


def test_probe_nothing_new(page, monkeypatch):
    page("### 1.48.0\n### 1.47.0\n")
    _fake_bucket({"1.48.0": 6, "1.47.0": 14}, monkeypatch)
    missing, pending, errors, lines = rn.check({"product": [OS]}, NOW)
    assert (missing, pending, errors) == ([], [], [])
    assert any("✅ Luxonis OS: latest release `1.48.0`" in l for l in lines)


def test_probe_unexpected_status_is_an_error(page, monkeypatch):
    page("### 1.48.0\n")
    _fake_bucket({}, monkeypatch, error_status=500)
    _, _, errors, _ = rn.check({"product": [OS]}, NOW)
    assert len(errors) == 1 and "HTTP 500" in errors[0][1]


def test_probe_candidates():
    c = rn.probe_candidates("1.48.0")
    assert c[:3] == ["1.48.1", "1.48.2", "1.48.3"]
    assert {"1.49.0", "1.49.2", "1.52.3", "2.0.0"} <= set(c)
    assert "1.48.0" not in c


def test_source_must_be_unique(page):
    page("### 1.0.0\n")
    with pytest.raises(ValueError):
        rn.check({"product": [{**OS, "latest_url": "x"}]}, NOW)


def test_issue_state_round_trip():
    product = {"name": "Luxonis OS"}
    missing = [(product, rn.Release("1.49.0", "1.49.0", NOW, "u")),
               (product, rn.Release("1.48.1", "1.48.1", NOW, "u"))]
    keys = rn.missing_keys(missing)
    assert keys == ["Luxonis_OS@1.48.1", "Luxonis_OS@1.49"]
    body = rn.issue_body(keys, "## report\n")
    assert body.startswith(rn.MARKER)
    assert rn.STATE.search(body).group(1).split(",") == keys


def test_update_issue_mentions_only_new_and_closes(monkeypatch):
    calls = []
    product = {"name": "oakctl"}
    old = rn.issue_body(["oakctl@0.32"], "old")
    monkeypatch.setattr(rn, "find_issue", lambda repo: ("7", old))
    monkeypatch.setattr(rn, "_gh", lambda *a: calls.append(a) or "")

    rn.update_issue("o/r", [(product, rn.Release("0.32.0", "0.32.0", NOW, "u"))], "r", ["someone"], "")
    assert [c[1] for c in calls] == ["edit"]  # same release as last run: no comment

    calls.clear()
    rn.update_issue("o/r", [(product, rn.Release("0.33.0", "0.33.0", NOW, "u"))], "r", ["someone"], "")
    assert [c[1] for c in calls] == ["edit", "comment"]
    assert "@someone" in calls[1][-1] and "oakctl 0.33" in calls[1][-1]

    calls.clear()
    rn.update_issue("o/r", [], "r", ["someone"], "")
    assert [c[1] for c in calls] == ["close"]
