import datetime
import json
import os
import sys
from github import Github
from github.GithubException import UnknownObjectException as GithubUnknownObjectException


class NoReleasesFound(Exception):
  pass


class Repo:
  def __init__(self, repo):
    self.repo = repo

    self.releases = self.repo.get_releases()
    if self.releases.totalCount == 0:
      raise NoReleasesFound

    self.last_release_timestamp = self.releases[0].created_at.timestamp()
    self.default_branch = self.repo.default_branch
    self.commits = self.repo.get_commits(since=self.releases[0].created_at, sha=self.default_branch)


def collect_repos(org):
  """Collect non-archived repos that have releases from a GitHub organization."""
  repos = []
  for repo in org.get_repos(sort="full_name"):
    if repo.archived is False:
      print('Processing {}...'.format(repo.name))
      try:
        repos.append(Repo(repo))
      except NoReleasesFound:
        pass
  return repos


def sort_repos(repos):
  """Sort repos by last release timestamp, most recent first."""
  return sorted(repos, key=lambda repo: repo.last_release_timestamp, reverse=True)


def compute_new_commits(repo):
  """Compute the number of new commits since the last release."""
  new_commits = 0
  try:
    new_commits = repo.commits.totalCount - 1
    if new_commits < 0:
      new_commits = 0
  except GithubUnknownObjectException:
    pass
  return new_commits


def format_release(release):
  """Format a single release into a dictionary for JSON output."""
  return {
    "version": release.tag_name,
    "release_date": release.created_at.isoformat(),
    "title": release.title,
    "body": release.body,
    "href": release.html_url
  }


def build_repo_json(repo):
  """Build the JSON-serializable dictionary for a single repo."""
  new_commits = compute_new_commits(repo)

  releases = [format_release(release) for release in repo.releases]

  return {
    "name": repo.repo.name,
    "releases": releases,
    "new_commits": new_commits,
    "default_branch": repo.default_branch
  }


def build_json_output(repos):
  """Build the full JSON output list from a list of Repo objects."""
  return [build_repo_json(repo) for repo in repos]


def write_json(json_out, path='_data/repos.json'):
  """Write JSON output to a file."""
  with open(path, 'w') as outfile:
    json.dump(json_out, outfile, indent=2, ensure_ascii=False)


def main():
  g = Github(os.environ['GITHUB_TOKEN'], per_page=100)
  org = g.get_organization('elementary')

  repos = collect_repos(org)
  repos = sort_repos(repos)
  json_out = build_json_output(repos)
  write_json(json_out)


if __name__ == '__main__':
  main()
