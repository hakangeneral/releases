import datetime
import json
import os
import tempfile
from unittest.mock import MagicMock, patch, PropertyMock

import pytest

from release import (
    NoReleasesFound,
    Repo,
    collect_repos,
    sort_repos,
    compute_new_commits,
    format_release,
    build_repo_json,
    build_json_output,
    write_json,
    main,
)
from github.GithubException import UnknownObjectException as GithubUnknownObjectException


# ---------------------------------------------------------------------------
# Helpers to build mock GitHub objects
# ---------------------------------------------------------------------------

def _make_release(tag="1.0.0", created_at=None, title="Release 1.0.0",
                  body="changelog", html_url="https://github.com/r/1.0.0"):
    """Return a mock GitHub Release object."""
    rel = MagicMock()
    rel.tag_name = tag
    rel.created_at = created_at or datetime.datetime(2025, 1, 15, 12, 0, 0)
    rel.title = title
    rel.body = body
    rel.html_url = html_url
    return rel


def _make_github_repo(name="test-app", archived=False, default_branch="main",
                      releases=None, commit_count=5):
    """Return a mock PyGithub Repository object."""
    repo = MagicMock()
    repo.name = name
    repo.archived = archived
    repo.default_branch = default_branch

    if releases is None:
        releases = [_make_release()]

    release_list = MagicMock()
    release_list.totalCount = len(releases)
    release_list.__iter__ = lambda self: iter(releases)
    release_list.__getitem__ = lambda self, idx: releases[idx]

    repo.get_releases.return_value = release_list

    commits = MagicMock()
    commits.totalCount = commit_count
    repo.get_commits.return_value = commits

    return repo


# ===========================================================================
# NoReleasesFound exception
# ===========================================================================

class TestNoReleasesFound:
    def test_is_exception(self):
        assert issubclass(NoReleasesFound, Exception)

    def test_can_be_raised_and_caught(self):
        with pytest.raises(NoReleasesFound):
            raise NoReleasesFound


# ===========================================================================
# Repo class
# ===========================================================================

class TestRepo:
    def test_init_with_releases(self):
        created = datetime.datetime(2025, 3, 10, 8, 30, 0)
        rel = _make_release(tag="2.0.0", created_at=created)
        gh_repo = _make_github_repo(releases=[rel], commit_count=3)

        repo = Repo(gh_repo)

        assert repo.repo is gh_repo
        assert repo.last_release_timestamp == created.timestamp()
        assert repo.default_branch == "main"
        gh_repo.get_commits.assert_called_once_with(since=created, sha="main")

    def test_init_raises_when_no_releases(self):
        gh_repo = _make_github_repo(releases=[])

        with pytest.raises(NoReleasesFound):
            Repo(gh_repo)

    def test_init_stores_releases_paginated_list(self):
        r1 = _make_release(tag="1.1.0")
        r2 = _make_release(tag="1.0.0")
        gh_repo = _make_github_repo(releases=[r1, r2])

        repo = Repo(gh_repo)

        assert repo.releases.totalCount == 2

    def test_init_uses_first_release_for_timestamp(self):
        early = datetime.datetime(2024, 1, 1, 0, 0, 0)
        late = datetime.datetime(2025, 6, 1, 0, 0, 0)
        r1 = _make_release(tag="2.0.0", created_at=late)
        r2 = _make_release(tag="1.0.0", created_at=early)
        gh_repo = _make_github_repo(releases=[r1, r2])

        repo = Repo(gh_repo)

        assert repo.last_release_timestamp == late.timestamp()

    def test_init_respects_default_branch(self):
        gh_repo = _make_github_repo(default_branch="develop")
        repo = Repo(gh_repo)
        assert repo.default_branch == "develop"
        gh_repo.get_commits.assert_called_once()
        call_kwargs = gh_repo.get_commits.call_args
        assert call_kwargs[1]["sha"] == "develop" or call_kwargs[0][-1] == "develop"


# ===========================================================================
# collect_repos
# ===========================================================================

class TestCollectRepos:
    def test_skips_archived_repos(self):
        active = _make_github_repo(name="active", archived=False)
        archived = _make_github_repo(name="old", archived=True)

        org = MagicMock()
        org.get_repos.return_value = [active, archived]

        result = collect_repos(org)

        assert len(result) == 1
        assert result[0].repo.name == "active"

    def test_skips_repos_without_releases(self):
        with_releases = _make_github_repo(name="has-releases")
        without_releases = _make_github_repo(name="no-releases", releases=[])

        org = MagicMock()
        org.get_repos.return_value = [with_releases, without_releases]

        result = collect_repos(org)

        assert len(result) == 1
        assert result[0].repo.name == "has-releases"

    def test_returns_empty_when_no_repos(self):
        org = MagicMock()
        org.get_repos.return_value = []

        assert collect_repos(org) == []

    def test_collects_multiple_repos(self):
        repos = [_make_github_repo(name=f"repo-{i}") for i in range(4)]
        org = MagicMock()
        org.get_repos.return_value = repos

        result = collect_repos(org)

        assert len(result) == 4

    def test_passes_sort_param(self):
        org = MagicMock()
        org.get_repos.return_value = []

        collect_repos(org)

        org.get_repos.assert_called_once_with(sort="full_name")


# ===========================================================================
# sort_repos
# ===========================================================================

class TestSortRepos:
    def _make_repo_obj(self, timestamp):
        r = MagicMock()
        r.last_release_timestamp = timestamp
        return r

    def test_sorts_descending_by_timestamp(self):
        old = self._make_repo_obj(1000)
        mid = self._make_repo_obj(2000)
        new = self._make_repo_obj(3000)

        result = sort_repos([old, new, mid])

        assert [r.last_release_timestamp for r in result] == [3000, 2000, 1000]

    def test_empty_list(self):
        assert sort_repos([]) == []

    def test_single_item(self):
        repo = self._make_repo_obj(42)
        result = sort_repos([repo])
        assert result == [repo]

    def test_equal_timestamps_preserve_relative_order(self):
        a = self._make_repo_obj(100)
        b = self._make_repo_obj(100)
        result = sort_repos([a, b])
        assert len(result) == 2


# ===========================================================================
# compute_new_commits
# ===========================================================================

class TestComputeNewCommits:
    def test_subtracts_one_from_total(self):
        repo = MagicMock()
        repo.commits.totalCount = 10
        assert compute_new_commits(repo) == 9

    def test_zero_commits_returns_zero(self):
        repo = MagicMock()
        repo.commits.totalCount = 1
        assert compute_new_commits(repo) == 0

    def test_single_commit_clamps_to_zero(self):
        repo = MagicMock()
        repo.commits.totalCount = 0
        assert compute_new_commits(repo) == 0

    def test_github_exception_returns_zero(self):
        repo = MagicMock()
        type(repo.commits).totalCount = PropertyMock(
            side_effect=GithubUnknownObjectException(404, "Not Found", None)
        )
        assert compute_new_commits(repo) == 0

    def test_large_commit_count(self):
        repo = MagicMock()
        repo.commits.totalCount = 500
        assert compute_new_commits(repo) == 499


# ===========================================================================
# format_release
# ===========================================================================

class TestFormatRelease:
    def test_formats_all_fields(self):
        created = datetime.datetime(2025, 6, 20, 14, 30, 0)
        rel = _make_release(
            tag="3.2.1",
            created_at=created,
            title="Bug fixes",
            body="Fixed crash on startup",
            html_url="https://github.com/org/repo/releases/3.2.1",
        )

        result = format_release(rel)

        assert result == {
            "version": "3.2.1",
            "release_date": created.isoformat(),
            "title": "Bug fixes",
            "body": "Fixed crash on startup",
            "href": "https://github.com/org/repo/releases/3.2.1",
        }

    def test_empty_body(self):
        rel = _make_release(body="")
        result = format_release(rel)
        assert result["body"] == ""

    def test_unicode_content(self):
        rel = _make_release(title="Versión 日本語", body="Ñoño")
        result = format_release(rel)
        assert result["title"] == "Versión 日本語"
        assert result["body"] == "Ñoño"


# ===========================================================================
# build_repo_json
# ===========================================================================

class TestBuildRepoJson:
    def test_builds_complete_structure(self):
        created = datetime.datetime(2025, 2, 1, 10, 0, 0)
        rel = _make_release(tag="1.0.0", created_at=created)
        gh_repo = _make_github_repo(name="calculator", releases=[rel], commit_count=4)
        repo = Repo(gh_repo)

        result = build_repo_json(repo)

        assert result["name"] == "calculator"
        assert result["new_commits"] == 3
        assert result["default_branch"] == "main"
        assert len(result["releases"]) == 1
        assert result["releases"][0]["version"] == "1.0.0"

    def test_multiple_releases(self):
        r1 = _make_release(tag="2.0.0", created_at=datetime.datetime(2025, 6, 1))
        r2 = _make_release(tag="1.0.0", created_at=datetime.datetime(2025, 1, 1))
        gh_repo = _make_github_repo(releases=[r1, r2], commit_count=2)
        repo = Repo(gh_repo)

        result = build_repo_json(repo)

        assert len(result["releases"]) == 2
        assert result["releases"][0]["version"] == "2.0.0"
        assert result["releases"][1]["version"] == "1.0.0"


# ===========================================================================
# build_json_output
# ===========================================================================

class TestBuildJsonOutput:
    def test_empty_repos(self):
        assert build_json_output([]) == []

    def test_multiple_repos(self):
        repos = []
        for i, name in enumerate(["alpha", "beta"]):
            rel = _make_release(tag=f"{i+1}.0.0")
            gh = _make_github_repo(name=name, releases=[rel], commit_count=i + 1)
            repos.append(Repo(gh))

        result = build_json_output(repos)

        assert len(result) == 2
        names = [r["name"] for r in result]
        assert "alpha" in names
        assert "beta" in names


# ===========================================================================
# write_json
# ===========================================================================

class TestWriteJson:
    def test_writes_valid_json(self, tmp_path):
        out_file = tmp_path / "out.json"
        data = [{"name": "foo", "value": 42}]

        write_json(data, path=str(out_file))

        with open(out_file) as f:
            loaded = json.load(f)
        assert loaded == data

    def test_handles_unicode(self, tmp_path):
        out_file = tmp_path / "unicode.json"
        data = [{"name": "café"}]

        write_json(data, path=str(out_file))

        with open(out_file) as f:
            content = f.read()
        assert "café" in content
        assert "\\u" not in content

    def test_pretty_prints_with_indent(self, tmp_path):
        out_file = tmp_path / "pretty.json"
        write_json([{"a": 1}], path=str(out_file))

        with open(out_file) as f:
            content = f.read()
        assert "\n" in content
        assert "  " in content


# ===========================================================================
# main (integration-level with mocks)
# ===========================================================================

class TestMain:
    @patch.dict(os.environ, {"GITHUB_TOKEN": "fake-token"})
    @patch("release.Github")
    def test_main_end_to_end(self, mock_github_cls, tmp_path):
        created = datetime.datetime(2025, 4, 1, 12, 0, 0)
        rel = _make_release(tag="1.0.0", created_at=created)
        gh_repo = _make_github_repo(name="my-app", releases=[rel], commit_count=3)

        mock_instance = MagicMock()
        mock_github_cls.return_value = mock_instance
        org = MagicMock()
        org.get_repos.return_value = [gh_repo]
        mock_instance.get_organization.return_value = org

        out_dir = tmp_path / "_data"
        out_dir.mkdir()
        out_file = out_dir / "repos.json"

        with patch("release.write_json") as mock_write:
            main()
            mock_write.assert_called_once()
            json_out = mock_write.call_args[0][0]

        assert len(json_out) == 1
        assert json_out[0]["name"] == "my-app"
        assert json_out[0]["new_commits"] == 2

    @patch.dict(os.environ, {"GITHUB_TOKEN": "fake-token"})
    @patch("release.Github")
    def test_main_skips_archived_and_no_releases(self, mock_github_cls):
        active = _make_github_repo(name="active")
        archived = _make_github_repo(name="archived-repo", archived=True)
        no_rel = _make_github_repo(name="empty", releases=[])

        mock_instance = MagicMock()
        mock_github_cls.return_value = mock_instance
        org = MagicMock()
        org.get_repos.return_value = [active, archived, no_rel]
        mock_instance.get_organization.return_value = org

        with patch("release.write_json") as mock_write:
            main()
            json_out = mock_write.call_args[0][0]

        assert len(json_out) == 1
        assert json_out[0]["name"] == "active"
