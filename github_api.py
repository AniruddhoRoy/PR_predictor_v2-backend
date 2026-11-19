import http.client
import json
import os
import re

from fastapi import HTTPException


def github_repository(url):
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/?", url.strip(), re.IGNORECASE)
    if not match:
        raise ValueError("Use a GitHub repository URL: https://github.com/owner/repository")
    owner, name = match.groups()
    name = name.removesuffix(".git")
    if name in ("", ".", ".."):
        raise ValueError("Invalid GitHub repository name")
    return f"{owner}/{name}"


def github_get(path):
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise HTTPException(503, "GitHub access is not configured")
    connection = http.client.HTTPSConnection("api.github.com", timeout=15)
    try:
        connection.request("GET", path, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
            "User-Agent": "PR-Predictor",
        })
        response = connection.getresponse()
        body = response.read()
        if response.status == 404:
            raise HTTPException(404, "GitHub resource not found or token cannot access it")
        if response.status == 401:
            raise HTTPException(502, "GitHub rejected the configured token")
        if response.status in (403, 429):
            raise HTTPException(503, "GitHub access denied or rate limit reached")
        if response.status != 200:
            raise HTTPException(502, "Could not fetch data from GitHub")
        return json.loads(body)
    except (OSError, http.client.HTTPException, ValueError):
        raise HTTPException(502, "Could not fetch data from GitHub")
    finally:
        connection.close()


def fetch_pull_requests(repo_url):
    repository = github_repository(repo_url)
    results = []
    page = 1
    while True:
        pulls = github_get(f"/repos/{repository}/pulls?state=all&per_page=100&page={page}")
        for pull in pulls:
            results.append({
                "number": pull["number"],
                "name": pull["title"],
                "labels": [label["name"] for label in pull["labels"]],
                "status": "merged" if pull.get("merged_at") else pull["state"],
                "url": pull["html_url"],
            })
        if len(pulls) < 100:
            return results
        page += 1


def github_list(path, key=None):
    results = []
    page = 1
    separator = "&" if "?" in path else "?"
    while True:
        response = github_get(f"{path}{separator}per_page=100&page={page}")
        items = response.get(key) if key and isinstance(response, dict) else response
        if not isinstance(items, list):
            raise HTTPException(502, "GitHub returned an invalid list")
        results.extend(items)
        if len(items) < 100:
            return results
        page += 1


def fetch_pull_request(repo_url, pull_number):
    repository = github_repository(repo_url)
    path = f"/repos/{repository}/pulls/{pull_number}"
    pull = github_get(path)
    if pull["changed_files"] > 3000:
        raise HTTPException(413, "Pull request exceeds GitHub's 3000-file limit")

    files = github_list(path + "/files")
    commits = github_list(path + "/commits")
    reviews = github_list(path + "/reviews")
    comments = github_list(f"/repos/{repository}/issues/{pull_number}/comments")
    review_comments = github_list(path + "/comments")
    data = {key: pull.get(key) for key in (
        "number", "title", "body", "draft", "created_at", "updated_at", "closed_at", "merged_at",
        "mergeable", "mergeable_state", "additions", "deletions", "changed_files",
    )}
    data.update({
        "repository": repository,
        "url": pull["html_url"],
        "status": "merged" if pull.get("merged_at") else pull["state"],
        "author": (pull.get("user") or {}).get("login"),
        "labels": [label["name"] for label in pull["labels"]],
        "base": {key: pull["base"].get(key) for key in ("ref", "sha", "label")},
        "head": {key: pull["head"].get(key) for key in ("ref", "sha", "label")},
        "commit_count": pull["commits"],
        "files": [{key: file.get(key) for key in (
            "filename", "previous_filename", "status", "additions", "deletions", "changes", "patch",
        )} for file in files],
        "commits": [{"sha": commit["sha"], "message": commit["commit"]["message"],
                     "author": commit["commit"].get("author")} for commit in commits],
        "reviews": [{"user": (review.get("user") or {}).get("login"),
                     **{key: review.get(key) for key in ("state", "body", "submitted_at", "commit_id")}} for review in reviews],
        "comments": [{"user": (comment.get("user") or {}).get("login"),
                      **{key: comment.get(key) for key in ("body", "created_at", "updated_at")}} for comment in comments],
        "review_comments": [{"user": (comment.get("user") or {}).get("login"),
                             **{key: comment.get(key) for key in (
                                 "body", "path", "line", "original_line", "diff_hunk", "commit_id", "created_at",
                             )}} for comment in review_comments],
        "warnings": [],
    })
    # GitHub can omit binary/large patches or shorten a textual patch.
    data["files_without_patch"] = [file["filename"] for file in files if not file.get("patch")]
    data["files_with_partial_patch"] = [file["filename"] for file in files if file.get("patch") and (
        sum(line.startswith("+") for line in file["patch"].splitlines()) != file["additions"] or
        sum(line.startswith("-") for line in file["patch"].splitlines()) != file["deletions"]
    )]
    if data["files_without_patch"] or data["files_with_partial_patch"]:
        data["warnings"].append("Some file patches are missing or incomplete; those code changes cannot be fully reviewed.")
    if len(commits) < pull["commits"]:
        data["warnings"].append("Commit history is incomplete; GitHub's pull-request endpoint returns at most 250 commits.")

    # CI permissions may differ from pull-request permissions. Report unavailable data.
    head = pull["head"]["sha"]
    for name, endpoint, key in (
        ("checks", f"/repos/{repository}/commits/{head}/check-runs?filter=latest", "check_runs"),
        ("statuses", f"/repos/{repository}/commits/{head}/statuses", None),
    ):
        try:
            entries = github_list(endpoint, key)
        except HTTPException as error:
            if error.status_code not in (403, 404, 503):
                raise
            data[name] = None
            data["warnings"].append(f"GitHub {name} are unavailable: {error.detail}")
        else:
            fields = ("name", "status", "conclusion", "started_at", "completed_at", "output") if name == "checks" else (
                "context", "state", "description", "created_at",
            )
            data[name] = [{key: entry.get(key) for key in fields} for entry in entries]

    latest = github_get(path)
    if any(latest[branch]["sha"] != pull[branch]["sha"] for branch in ("base", "head")):
        raise HTTPException(409, "Pull request changed while fetching; try again")
    if len(files) != pull["changed_files"]:
        raise HTTPException(502, "Could not fetch all changed files")
    return data
