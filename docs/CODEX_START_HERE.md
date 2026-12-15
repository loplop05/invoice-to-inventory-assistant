# Start Here in Codex

This file helps Codex continue the project without repeating a full repository review every session.

## How to continue

1. Open the `invoice-to-inventory-assistant` project folder in Codex.
2. Codex should follow the root `AGENTS.md` project instructions.
3. At the start of a new session, have Codex read `docs/PROJECT_HANDOFF.md` and `docs/PROJECT_CHECKLIST.md`.
4. Ask it to work on one unchecked checklist item at a time.

Codex should not scan every file by default. It should inspect only the files needed for the current task and verify the actual code before changing it. This keeps the project context in the handoff files while still letting Codex work accurately on the relevant code.

## Copy-and-paste prompt

```text
Continue the Invoice-to-Inventory Assistant from this project folder.

Follow AGENTS.md. First read docs/PROJECT_HANDOFF.md and docs/PROJECT_CHECKLIST.md for the saved project context. Do not scan the entire repository by default; inspect only files needed for the current checklist item and confirm their current contents before editing.

Start with the first unchecked item in docs/PROJECT_CHECKLIST.md. Explain the step in beginner-friendly language before making changes. Keep the confirmed requirements and assumptions separate. Ask me one focused multiple-choice question only if a decision is needed. Do not repeat questions already answered in the handoff.

After finishing a checklist item, update docs/PROJECT_HANDOFF.md and docs/PROJECT_CHECKLIST.md so the next Codex session can continue from the new state. Do not claim a feature is implemented unless the code actually implements it.
```

## Important limitation

These files preserve project decisions and progress so Codex does not need to rediscover them. They cannot guarantee that Codex will never inspect source code: when changing a feature, it still needs to read the specific files involved.
