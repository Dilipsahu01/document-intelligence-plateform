# Contributing Guidelines

Thank you for your interest in the **Document Intelligence Platform**. Please review the guidelines below before opening an issue or submitting a pull request.

## Reporting Bugs & Requesting Features

- **Bugs:** Use the [Bug Report](.github/ISSUE_TEMPLATE/bug_report.md) template and include reproduction steps, environment details, and relevant logs (never include API keys or credentials).
- **Enhancements:** Use the [Feature Request](.github/ISSUE_TEMPLATE/feature_request.md) template to describe the use case and proposed behavior.
- **Security Issues:** Do **not** open a public issue. Follow [SECURITY.md](SECURITY.md) instead.

## Development Workflow

1. Fork or branch from `v2` (never push directly to `main`, which is protected by CI and review rules).
2. Keep changes focused and well-scoped; preserve existing comments and docstrings unless they are directly affected.
3. Verify all checks locally before opening a pull request:
   - **Backend:** Run the Pytest suite (`cd backend && uv run pytest -v`).
   - **Frontend:** Run TypeScript type checking and the Next.js production build (`cd frontend && npx tsc --noEmit && npm run build`).
4. Complete the checklist in the [Pull Request Template](.github/pull_request_template.md).

## Licensing & Copyright

All contributions and repository contents are governed by the terms in [LICENSE](LICENSE).
