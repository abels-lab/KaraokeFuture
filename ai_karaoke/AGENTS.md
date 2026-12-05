# AI Karaoke Git & Pull Request Workflow

When finishing code changes in this repository, always deliver them via a clean Pull Request targeting `main`:

1. **Branch off `main`**: Create a new `fix/<short-name>` or `feature/<short-name>` branch from up-to-date `main` (if the current worktree has unrelated uncommitted changes, stash or isolate them so only this task's files are committed).
2. **Verify & Commit**: Run relevant unit tests, stage only the files for this task, and commit with a clear message.
3. **Push & Open PR**: Push the branch to `origin` and open a Pull Request against `main` using `gh pr create`.
4. **Merge**: Merge the PR into `main` (e.g., `gh pr merge --merge --delete-branch`) once checks pass, and verify `main` is clean.
