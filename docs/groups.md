# Working together: read a public project

The page Group shows the open issues and pull requests of a public GitHub repository, read only. It is off at first.

Group does not invite people into your Hub or share chats or task boards.
Each person uses their own GitHub login to take part on GitHub.
Keep device links and owner access private.

## Set it up

1. In `config/hub.json`, in the project's row under `workspaces`, set `"github": "sample/kit"` to the owner and the name of the public repository.
   If your GitHub name differs from the owner of the repository, add `"github_user": "Sam"`.
2. Restart the Hub: it reads these settings at its start.
3. Run `bin/hub plugin group on` and open Group in the sidebar of the project. `bin/hub plugin group off` turns it off for all repositories.

## What it shows

- Up to 12 issues from the first 30 open items, and the 4 newest open pull requests. A title opens its page on GitHub.
- **Waiting for you:** an issue assigned to you, or a pull request that names you as a reviewer.
- **Over 3 days:** nothing has changed on GitHub for that long.
- **Checks:** the check runs of the newest commit. Skipped and neutral runs do not block a pass. More than 100 runs show as unknown. Branch rules, team
  reviews and separate commit statuses are not looked at.

## What leaves your computer

The Hub sends the name of the repository and the commit numbers of the pull requests to `api.github.com`, without signing in. It waits at least ten minutes per
repository between two rounds, because GitHub limits reads without an account. Only short fields are kept, and the list never goes into a message to an AI.

A private repository looks to the Hub like one that does not exist. This version has no private access.
