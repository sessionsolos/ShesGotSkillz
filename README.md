# Claude writing standards

Single source of truth for anti-AI-slop writing rules across every Claude surface and account. Nothing syncs automatically between surfaces or between accounts, so every location below is a copy that gets re-pushed when a file here changes.

## What's in here

| File | What it is |
|---|---|
| `writing-standards.md` | Always-on constraints. Applies during generation. |
| `skills/humanizer/SKILL.md` | On-demand audit pass. Applies to finished text. |
| `install.sh` | Copies both into the Claude Code locations on this machine. |

The two files split along a real line. Constraints can run ambiently because they filter as text is produced. The audit loop cannot, because it needs a finished draft to interrogate. Keep that split when editing. Anything that reads as "never do X" belongs in `writing-standards.md`. Anything with sequential steps or a worked example belongs in the skill.

## Where each file goes

### Claude Code (scriptable)

Run `./install.sh`. It writes `writing-standards.md` to `~/.claude/CLAUDE.md` and the skill to `~/.claude/skills/humanizer/`. Global CLAUDE.md applies to every session on the machine regardless of project.

Repeat per machine, or symlink `~/.claude` to a synced folder.

### claude.ai (manual, per account)

1. Settings, then Profile. Paste the contents of `writing-standards.md` into the preferences field, below any existing operating instructions.
2. Settings, then Capabilities, then Skills. Upload `humanizer.zip` (regenerate with `zip -r humanizer.zip humanizer/` from inside `skills/`).

Both steps repeat for each account. Preferences are account-wide but not account-portable.

### Unverified surfaces

Claude Design, Cowork, and the Desktop app were not confirmed to read either location. Desktop and CLI have historically kept separate skill storage. Test with a throwaway prompt on each before assuming coverage.

## Conflicts to watch

Custom Styles override profile preferences where the two disagree. If you run a Style, keep formatting instructions out of it.

Enterprise accounts may have admin-managed settings that block skill uploads. If the Skills option is missing, that is the reason.

## Editing rules

Change the file here first, then re-push to every location. Do not edit `~/.claude/CLAUDE.md` or an installed skill directly; that is how the copies drift out of sync and you lose track of which one is current.
