import datetime
import json
import os
import sys
from github import Github
from github.GithubException import GithubException
from github.GithubException import UnknownObjectException as GithubUnknownObjectException

token = os.environ.get('GITHUB_TOKEN')
if not token:
  print('Error: GITHUB_TOKEN environment variable is not set.', file=sys.stderr)
  print('Create a token at https://github.com/settings/tokens with repo permissions.', file=sys.stderr)
  sys.exit(1)

try:
  g = Github(token, per_page=100)
except GithubException as e:
  print('Error: Failed to authenticate with GitHub: {}'.format(e), file=sys.stderr)
  sys.exit(1)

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
    self.commits = self.repo.get_commits(since=self.releases[0].created_at,sha=self.default_branch)

try:
  org = g.get_organization('elementary')
except GithubException as e:
  print('Error: Failed to fetch organization "elementary": {}'.format(e), file=sys.stderr)
  sys.exit(1)

repos = []
for repo in org.get_repos(sort="full_name"):
  if repo.archived is False:
    print ('Processing {}...'.format(repo.name))
    try:
      repos.append(Repo(repo))
    except NoReleasesFound:
      pass
    except GithubException as e:
      print('Warning: GitHub API error processing {}: {}'.format(repo.name, e), file=sys.stderr)
    except Exception as e:
      print('Warning: Unexpected error processing {}: {}'.format(repo.name, e), file=sys.stderr)

repos = sorted(repos, key=lambda repo: repo.last_release_timestamp, reverse=True)

json_out = []
for repo in repos:
  new_commits = 0
  try:
    # Remove 1 commit, since the release commit itself seems to get included
    new_commits = repo.commits.totalCount - 1
    if new_commits < 0:
      new_commits = 0
  except GithubUnknownObjectException as e:
    print('Warning: Could not fetch commits for {}: {}'.format(repo.repo.name, e), file=sys.stderr)
  except GithubException as e:
    print('Warning: GitHub API error fetching commits for {}: {}'.format(repo.repo.name, e), file=sys.stderr)

  releases = []
  for release in repo.releases:
    release_date = datetime.datetime.fromtimestamp(repo.last_release_timestamp).strftime("%Y-%m-%d")
    releases.append ({
      "version": release.tag_name,
      "release_date": release.created_at.isoformat(),
      "title": release.title,
      "body": release.body,
      "href": release.html_url
    })

  json_out.append ({
    "name": repo.repo.name,
    "releases": releases,
    "new_commits": new_commits,
    "default_branch": repo.default_branch
  })
  
try:
  with open('_data/repos.json', 'w') as outfile:
    json.dump(json_out, outfile, indent=2, ensure_ascii=False)
except OSError as e:
  print('Error: Failed to write _data/repos.json: {}'.format(e), file=sys.stderr)
  sys.exit(1)

print('Successfully wrote {} repos to _data/repos.json'.format(len(json_out)))
