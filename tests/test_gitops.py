import pytest

from conftest import git
from koi import gitops


@pytest.mark.parametrize("url", [
    "https://github.com/ivannaranjo999/koi.git",
    "https://github.com/ivannaranjo999/koi",
    "git@github.com:ivannaranjo999/koi.git",
    "git@github-koi:ivannaranjo999/koi.git",
])
def test_github_slug(repo, url):
    git("remote", "add", "origin", url, cwd=repo)
    assert gitops.github_slug(repo, "origin") == "ivannaranjo999/koi"


def test_non_github_remote(repo):
    git("remote", "add", "origin", "git@gitlab.com:someone/thing.git", cwd=repo)
    assert gitops.github_slug(repo, "origin") is None
