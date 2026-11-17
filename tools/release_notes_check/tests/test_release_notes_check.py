import datetime as dt

from tools.release_notes_check import check as rn

NOW = dt.datetime(2026, 11, 17, tzinfo=dt.timezone.utc)


def test_normalize():
    assert rn.normalize("v3.0.0-rc.4") == rn.normalize("3.0.0rc4") == "3rc4"
    assert rn.normalize("2.30.0.0") == rn.normalize("2.30") == "2.30"
    assert rn.normalize("3.12.1") == "3.12.1"
    assert rn.normalize("3.0.0a15") == rn.normalize("v3.0.0-alpha.15")
    assert rn.normalize("3.12.0") != rn.normalize("3.12.1")


def _release(tag, days_ago, **kw):
    published = (NOW - dt.timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")
    return {"tag_name": tag, "published_at": published, "html_url": f"https://x/{tag}",
            "draft": False, "prerelease": False, **kw}


def test_check_reports_missing_pending_and_skips(tmp_path, monkeypatch):
    page = tmp_path / "notes.mdoc"
    page.write_text("# Release Notes\n### DepthAI 3.12.0\n### DepthAI 3.0.0rc4\n#### DepthAI 3.11.0\n")
    monkeypatch.setattr(rn, "REPO_ROOT", tmp_path)
    config = {"grace_days": 3, "product": [{
        "name": "DepthAI v3", "github": "luxonis/depthai-core", "tag": r"^v(3\.\d+\.\d+(?:-rc\.\d+)?)$",
        "page": "notes.mdoc", "heading": r"^#{2,4} DepthAI (3\.\S+)\s*$", "min_version": "3.0.0",
        "ignore": ["3.2.0"],
    }]}
    releases = [
        _release("v3.13.0", 1),                     # pending (grace)
        _release("v3.12.1", 6),                     # missing
        _release("v3.12.0", 13),                    # documented
        _release("v3.11.0", 30),                    # documented as ####
        _release("v3.2.0", 300),                    # ignored
        _release("v3.2.0-rc.0", 303, prerelease=True),  # pre-release
        _release("v3.0.0-rc.4", 400),               # documented as 3.0.0rc4
        _release("v2.31.0", 10),                    # other product
        _release("v3.1.0", 5, draft=True),          # draft
    ]
    missing, pending, lines = rn.check(config, NOW, fetch=lambda repo: releases)
    assert [r.version for _, r in missing] == ["3.12.1"]
    assert [r.version for _, r in pending] == ["3.13.0"]
    assert any("Missing" in l and "v3.12.1" in l for l in lines)


def test_min_version_excludes_old_releases(tmp_path, monkeypatch):
    page = tmp_path / "notes.mdoc"
    page.write_text("### DepthAI 2.26.0\n")
    monkeypatch.setattr(rn, "REPO_ROOT", tmp_path)
    config = {"product": [{
        "name": "v2", "github": "x", "tag": r"^v(2\.\d+\.\d+)\.\d+$", "page": "notes.mdoc",
        "heading": r"^#{2,4} DepthAI (2\.\S+)\s*$", "min_version": "2.26.0",
    }]}
    missing, _, _ = rn.check(config, NOW, fetch=lambda repo: [_release("v2.26.0.0", 500), _release("v2.25.1.0", 600)])
    assert missing == []
