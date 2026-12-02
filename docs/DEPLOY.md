# Deploying to Vercel (free Hobby plan)

## First time
1. Create a free account at github.com and at vercel.com (sign in to Vercel with GitHub).
2. On GitHub: New repository -> name it -> Create (no README, no .gitignore).
3. In PowerShell, inside this folder:

       git init -b main
       git add .
       git commit -m "First version"
       git remote add origin https://github.com/YOUR-NAME/YOUR-REPO.git
       git push -u origin main

4. On Vercel: Add New -> Project -> import the repo -> leave all settings as they are -> Deploy.

## Updating the site
       git add .
       git commit -m "What changed"
       git push

## Refreshing market data (about weekly)
       .venv\Scripts\python -m portfolio_engine.snapshot
then commit and push as above. The live site uses `snapshot/` and never downloads data itself.

## Before pushing a bigger change
       .venv\Scripts\python tests\test_web_api.py

Note: `snapshot/` holds Yahoo Finance data, and `webapp/static/logos/` holds trademarks of their owners. Fine for a personal project, but review before any commercial use.
