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
            raise HTTPException(404, "GitHub repository not found or token cannot access it")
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
