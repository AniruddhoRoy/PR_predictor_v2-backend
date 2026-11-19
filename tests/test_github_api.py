import copy
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException

from github_api import fetch_pull_request, fetch_pull_requests


def pull_fixture():
    return {
        "number": 12, "title": "Fix validation", "body": "Reject invalid input", "state": "open",
        "html_url": "https://github.com/example/backend/pull/12", "user": {"login": "author"},
        "labels": [{"name": "bug"}], "changed_files": 1, "commits": 1,
        "base": {"sha": "a" * 40, "ref": "main"}, "head": {"sha": "b" * 40, "ref": "fix"},
    }


def file_fixture(index=0):
    return {"filename": f"src/file{index}.py", "status": "modified", "additions": 1, "deletions": 1,
            "changes": 2, "patch": "@@ -1 +1 @@\n-old\n+new"}


class PullRequestListTests(unittest.TestCase):
    def test_full_page_does_not_fetch_the_rest_of_the_repository(self):
        pulls = [{**pull_fixture(), "number": number} for number in range(200, 100, -1)]
        with patch("github_api.github_get", side_effect=[pulls, AssertionError("Only one GitHub page should be fetched")]) as github:
            result = fetch_pull_requests("https://github.com/example/backend", page=3, limit=100)
        self.assertEqual(len(result), 100)
        self.assertEqual(result[0]["number"], 200)
        github.assert_called_once()
        query = parse_qs(urlsplit(github.call_args.args[0]).query)
        self.assertEqual(query["page"], ["3"])
        self.assertEqual(query["per_page"], ["100"])
        self.assertEqual(query["state"], ["all"])

    def test_list_preserves_labels_and_open_closed_merged_states(self):
        pulls = [pull_fixture(), {**pull_fixture(), "number": 13, "state": "closed"},
                 {**pull_fixture(), "number": 14, "state": "closed", "merged_at": "2026-11-20T00:00:00Z"}]
        with patch("github_api.github_get", return_value=pulls):
            result = fetch_pull_requests("https://github.com/example/backend")
        self.assertEqual([pull["status"] for pull in result], ["open", "closed", "merged"])
        self.assertEqual(result[0]["labels"], ["bug"])
        self.assertEqual(result[0]["name"], pulls[0]["title"])
        self.assertEqual(result[0]["url"], pulls[0]["html_url"])
        with patch("github_api.github_get", return_value=[]) as github:
            self.assertEqual(fetch_pull_requests("https://github.com/example/backend", page=4), [])
            github.assert_called_once()


class PullRequestContextTests(unittest.TestCase):
    def setUp(self):
        self.pull = pull_fixture()
        self.resources = {
            "/pulls/12/files": [file_fixture()],
            "/pulls/12/commits": [{"sha": "b" * 40, "commit": {"message": "Fix validation", "author": {"name": "Author"}}}],
            "/pulls/12/reviews": [{"state": "APPROVED", "body": "Looks good", "user": {"login": "reviewer"}}],
            "/issues/12/comments": [{"body": "Please add a test", "user": {"login": "reader"}}],
            "/pulls/12/comments": [{"body": "Check this branch", "path": "src/file0.py", "line": 1, "diff_hunk": "@@ -1 +1 @@"}],
            f"/commits/{'b' * 40}/check-runs": [{"name": "tests", "status": "completed", "conclusion": "success"}],
            f"/commits/{'b' * 40}/statuses": [{"context": "lint", "state": "success"}],
        }
        self.calls = []

    def github(self, path):
        self.calls.append(path)
        url = urlsplit(path)
        suffix = url.path.removeprefix("/repos/example/backend")
        if suffix == "/pulls/12":
            return copy.deepcopy(self.pull)
        entries = self.resources[suffix]
        if isinstance(entries, Exception):
            raise entries
        page = int(parse_qs(url.query)["page"][0])
        items = copy.deepcopy(entries[(page - 1) * 100:page * 100])
        return {"check_runs": items} if suffix.endswith("/check-runs") else items

    def fetch(self):
        with patch("github_api.github_get", side_effect=self.github):
            return fetch_pull_request("https://github.com/example/backend", 12)

    def test_context_includes_patches_discussion_and_ci(self):
        result = self.fetch()
        self.assertEqual(result["files"][0]["patch"], file_fixture()["patch"])
        self.assertEqual(result["commits"][0]["message"], "Fix validation")
        self.assertEqual(result["reviews"][0]["state"], "APPROVED")
        self.assertEqual(result["comments"][0]["body"], "Please add a test")
        self.assertEqual(result["review_comments"][0]["line"], 1)
        self.assertEqual(result["checks"][0]["conclusion"], "success")
        self.assertEqual(result["statuses"][0]["state"], "success")
        self.assertEqual(result["warnings"], [])

    def test_every_collection_is_paginated(self):
        self.pull.update(changed_files=101, commits=101)
        self.resources["/pulls/12/files"] = [file_fixture(index) for index in range(101)]
        for key, entries in self.resources.items():
            if not key.endswith("/files"):
                self.resources[key] = entries * 101
        result = self.fetch()
        for key in ("files", "commits", "reviews", "comments", "review_comments", "checks", "statuses"):
            self.assertEqual(len(result[key]), 101, key)
        self.assertEqual(result["files"][-1]["filename"], "src/file100.py")
        self.assertEqual(sum("page=2" in call for call in self.calls), 7)

    def test_missing_and_partial_data_is_reported(self):
        self.pull.update(changed_files=2, commits=300)
        first, second = file_fixture(), file_fixture(1)
        first["patch"] = None
        second["additions"] = 5
        self.resources["/pulls/12/files"] = [first, second]
        self.resources[f"/commits/{'b' * 40}/check-runs"] = HTTPException(503, "Not available")
        result = self.fetch()
        self.assertEqual(result["files_without_patch"], [first["filename"]])
        self.assertEqual(result["files_with_partial_patch"], [second["filename"]])
        self.assertIsNone(result["checks"])
        self.assertEqual(len(result["warnings"]), 3)
        self.assertTrue(result["statuses"])

    def test_changed_snapshot_is_rejected(self):
        def changing(path):
            result = self.github(path)
            if path.endswith("/pulls/12") and len(self.calls) > 1:
                result["head"]["sha"] = "c" * 40
            return result
        with patch("github_api.github_get", side_effect=changing), self.assertRaises(HTTPException) as error:
            fetch_pull_request("https://github.com/example/backend", 12)
        self.assertEqual(error.exception.status_code, 409)

    def test_missing_files_and_github_limit_are_rejected(self):
        self.pull["changed_files"] = 2
        with self.assertRaises(HTTPException) as error:
            self.fetch()
        self.assertEqual(error.exception.status_code, 502)
        self.calls.clear()
        self.pull["changed_files"] = 3001
        with self.assertRaises(HTTPException) as error:
            self.fetch()
        self.assertEqual(error.exception.status_code, 413)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main()
