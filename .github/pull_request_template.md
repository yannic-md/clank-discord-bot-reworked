## 📝 Description

<!-- What does this PR do and why? Keep it short and focus on the "why". -->

## 🔗 Related issues

<!-- Use "Closes #123" so the issue is closed automatically when this PR is merged. -->

Closes #

## 🏷️ Type of change

<!-- Check everything that applies. -->

- [ ] 🐛 Bug fix (non-breaking change that fixes an issue)
- [ ] ✨ New feature (non-breaking change that adds functionality)
- [ ] 💥 Breaking change (existing behavior, commands or data change)
- [ ] ♻️ Refactor (no functional change)
- [ ] 📚 Documentation
- [ ] 🌍 Translation / new language
- [ ] 🧪 Tests
- [ ] 🔧 Chore (CI, Docker, dependencies, tooling)

## 🧩 Affected module(s)

<!-- e.g. Embed-& Container-Builder, Giveaways, Support, Security, Global-Chat, Settings, Core -->

## 🧪 How was this tested?

<!-- Describe how you verified your change, e.g. which commands/buttons you tried on a test server. -->

## 📸 Screenshots

<!-- Optional: add screenshots for anything that changes how the bot looks in Discord (embeds, containers, buttons, ...). -->

## ✅ Checklist

- [ ] My branch is based on an up-to-date `main` and the PR targets `main`.
- [ ] My commits follow the conventional style used in this project (`feat:`, `fix:`, `refactor:`, `docs:`, ...).
- [ ] `ruff check` and `ruff format --check` pass.
- [ ] `mypy .` passes (new code is fully type-hinted).
- [ ] I added or updated tests where it makes sense.
- [ ] New or changed user-facing text lives in `locales/` and exists for **all** languages - checked with `python -m scripts.locales.check_command_locales` and `python -m scripts.locales.check_locale_completeness`.
- [ ] Database model changes include an Alembic migration (`alembic revision --autogenerate`, then `alembic upgrade head`).
- [ ] I updated the documentation / README if behavior or setup changed.
- [ ] I did not commit secrets (`.env`, tokens, passwords).

## 💬 Notes for reviewers

<!-- Optional: anything that needs special attention, open questions, follow-up work, ... -->
