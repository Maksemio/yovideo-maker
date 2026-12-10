# Publishing YoVideo Maker to GitHub (future step — not done yet)

The repo is kept publish-ready at all times. When you're ready:

## 1. Pre-publish audit (automated checks)

```bash
git status                      # working tree clean
git ls-files | grep -E '^data/|node_modules|dist/'   # must be empty
uv sync --extra dev && uv run pytest -q               # green
./install.sh --dry-run          # plan prints correctly
```

Manual checks:
- [ ] No secrets anywhere: `grep -rn "sk-or-\|GOOGLE_CLIENT_SECRET=\|api_key" --include="*.py" --include="*.md" .` (docs examples only)
- [ ] `LICENSE` (MIT) present; `studio/assets/fonts/OFL.txt` attribution present
- [ ] `docs/MODEL_REGISTRY.md` licences reviewed for every bundled/downloadable model
- [ ] README screenshot(s) — capture Dashboard/Create/Library from the running app and drop into `docs/screenshots/`
- [ ] CHANGELOG "Unreleased" renamed to the release version/date

## 2. Create the public repo (one-time, ~2 minutes)

```bash
brew install gh
gh auth login                   # YOUR GitHub account (browser) — only manual step
gh repo create yovideo-maker --public --source=. --remote=origin --push
```

## 3. Verify

```bash
gh run watch                    # CI: macOS + Ubuntu matrix must go green
gh release create v0.1.0 --title "YoVideo Maker v0.1.0" --notes-file CHANGELOG.md
```

## 4. After publishing

- Pin/install the app from the repo URL in README (clone → `./install.sh`).
- Enable GitHub Actions (done via `.github/workflows/ci.yml`), Dependabot optional.
- Never commit `data/`, model weights, API keys, or OAuth tokens — `.gitignore` + CI secret scan guard this.
