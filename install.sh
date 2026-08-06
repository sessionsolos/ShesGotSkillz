#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLAUDE_DIR="${HOME}/.claude"
STAMP="$(date +%Y%m%d-%H%M%S)"

mkdir -p "${CLAUDE_DIR}/skills"

# --- Skill: safe to replace, backup first ---
if [ -d "${CLAUDE_DIR}/skills/humanizer" ]; then
  mv "${CLAUDE_DIR}/skills/humanizer" "${CLAUDE_DIR}/skills/humanizer.bak-${STAMP}"
  echo "Backed up existing skill to skills/humanizer.bak-${STAMP}"
fi
mkdir -p "${CLAUDE_DIR}/skills/humanizer"
cp "${REPO}/skills/humanizer/SKILL.md" "${CLAUDE_DIR}/skills/humanizer/SKILL.md"
echo "Installed skill to ${CLAUDE_DIR}/skills/humanizer/SKILL.md"

# --- CLAUDE.md: never clobber, it may hold unrelated instructions ---
TARGET="${CLAUDE_DIR}/CLAUDE.md"
if [ ! -f "${TARGET}" ]; then
  cp "${REPO}/writing-standards.md" "${TARGET}"
  echo "Created ${TARGET}"
elif grep -q "^# Writing standards: no AI slop" "${TARGET}"; then
  cp "${TARGET}" "${TARGET}.bak-${STAMP}"
  echo "Existing ${TARGET} already contains this section."
  echo "Backed it up to CLAUDE.md.bak-${STAMP}. Merge the update by hand:"
  echo "  diff ${TARGET} ${REPO}/writing-standards.md"
else
  cp "${TARGET}" "${TARGET}.bak-${STAMP}"
  printf '\n\n' >> "${TARGET}"
  cat "${REPO}/writing-standards.md" >> "${TARGET}"
  echo "Appended standards to existing ${TARGET} (backup: CLAUDE.md.bak-${STAMP})"
fi

echo
echo "Claude Code done. claude.ai still needs the manual steps in README.md, per account."
