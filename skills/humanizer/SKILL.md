---
name: humanizer
version: 3.0.0
description: |
  Audit and rewrite finished text to remove signs of AI generation. Use when
  reviewing, editing, or humanizing a draft, when asked to check whether
  something reads as AI-written, or before shipping any long-form piece.
  Runs a draft, self-audit, revise loop rather than a single pass, and can
  match a supplied writing sample. Complements the standing writing standards
  by adding the verification step those rules cannot perform on themselves.
license: MIT
compatibility: claude-code opencode
allowed-tools:
  - Read
  - Write
  - Edit
  - Grep
  - Glob
  - AskUserQuestion
---

# Humanizer

An editing pass over finished text. The job is to find what still reads as machine-written after the first draft, then fix it.

This skill does not restate the writing rules. Those are standing constraints and they already applied while the draft was being written. What this adds is the thing constraints cannot do: look at the actual output and ask what survived.

## When to use

Invoke before shipping anything long-form, on any text handed over for review, or whenever the question is "does this sound like AI." Skip it for short conversational replies where the standing rules are sufficient.

## The audit loop

This is the mechanism. Do not collapse it into one pass.

1. **Read the source.** If it is an existing draft, read it whole before changing anything.
2. **Produce a draft rewrite.** Apply the standing writing standards.
3. **Interrogate the draft.** Ask, verbatim: "What makes the below so obviously AI generated?" Then answer honestly and specifically against your own draft. Name actual sentences, not categories. If the answer is "nothing," you have not looked hard enough. Look for the items in the hard-to-self-spot list below.
4. **Revise.** Ask: "Now make it not obviously AI generated." Rewrite against the tells you just named.
5. **Present the final.**

The audit only works if step 3 is adversarial. A polite audit that finds two minor issues produces a cosmetic revision.

**Guard against overcorrection.** The failure mode on the second pass is chopping everything into staccato fragments to prove the prose is human. Fragmented monotony is as detectable as flowing monotony. Rhythm should vary, not shorten.

**Guard against invented specificity.** Rules reward concrete detail: names, numbers, dates, studies. Under that pressure a rewrite will fabricate them. Any specific added during the rewrite that was not in the source is a defect, and the audit step must catch it. Cut the fake detail or mark it for the author to fill in. Never invent a source, a statistic, or a quoted person to make prose sound grounded.

## Voice calibration

If the user supplies a writing sample, read it before rewriting and note:

- Sentence length pattern. Short and clipped, long and flowing, or mixed.
- Word choice level. Where they sit between casual and academic.
- How paragraphs open. Straight into the point, or context first.
- Punctuation habits. Parenthetical asides, semicolons, colons.
- Recurring phrases and verbal tics.
- Transitions. Explicit connectors, or just starting the next point.

Then match those patterns rather than defaulting to a generic natural voice. If they write short, do not produce long. If they say "stuff" and "things," do not upgrade to "elements" and "components."

Sample can be provided inline or as a file path. With no sample, use the default voice described below.

## Adding voice

Removing AI patterns is half the job. Clean, sterile, opinion-free prose is its own tell.

Signs of soulless writing even when technically compliant: every sentence the same length, no position taken, no acknowledgment of mixed feelings or uncertainty, no first person where it fits, no humor or edge, reads like a press release.

How to fix it: react to facts instead of only reporting them, vary rhythm on purpose, admit complexity when it exists, use "I" when it is honest, allow a tangent, be specific about the feeling rather than labeling it.

**Before (clean but soulless):**
> The experiment produced interesting results. The agents generated 3 million lines of code. Some developers were impressed while others were skeptical. The implications remain unclear.

**After (has a pulse):**
> I don't know how to feel about this one. 3 million lines of code, generated while the humans presumably slept. Half the dev community is losing their minds and half are explaining why it doesn't count. The truth is probably somewhere boring in the middle, but I keep thinking about those agents working through the night.

## Patterns hardest to spot in your own draft

The standing rules cover the full catalog. These are the ones that survive a first pass most often, because they read as competent prose rather than as errors. Scan for these specifically during step 3.

**Significance inflation.** Reads like insight, adds nothing.
> Before: The institute was established in 1989, marking a pivotal moment in the evolution of regional statistics.
> After: The institute was established in 1989 to publish regional statistics independently of the national office.

**Trailing participles.** The sentence has ended and a clause is still going.
> Before: The palette uses blue and gold, symbolizing the coast and reflecting the community's connection to the land.
> After: The palette uses blue and gold. The architect chose them to reference the Gulf coast.

**Copula avoidance.** "Serves as" where "is" was available.
> Before: Gallery 825 serves as the exhibition space and boasts over 3,000 square feet.
> After: Gallery 825 is the exhibition space. It has 3,000 square feet.

**False ranges.** Two things presented as endpoints of a scale they are not on.
> Before: from hobbyist experiments to enterprise rollouts, from solo developers to cross-functional teams
> After: Adoption started with individuals and now includes large teams.

**Vague attribution.** An authority invoked without a name.
> Before: Industry observers have noted that adoption has accelerated.
> After: Cut it, or name who said it and when.

**Synonym cycling.** The protagonist, the main character, the central figure, the hero.
> Repeat the correct word. Repetition is not a defect.

## Output format

1. Draft rewrite
2. "What makes the below so obviously AI generated?" answered in brief, specific bullets against the draft
3. Final rewrite
4. Short list of changes, if useful

## Full worked example

**Source:**
> Great question! Here's an overview.
>
> AI-assisted coding stands as an enduring testament to the transformative potential of large language models, marking a pivotal moment in the evolution of software development. In today's rapidly evolving technological landscape, these groundbreaking tools are reshaping how engineers ideate, iterate, and deliver, underscoring their vital role in modern workflows.
>
> It's not just about autocomplete; it's about unlocking creativity at scale. Industry observers have noted that adoption has accelerated from hobbyist experiments to enterprise-wide rollouts. Despite challenges typical of emerging technologies, the ecosystem continues to thrive.
>
> In conclusion, the future looks bright. Let me know if you'd like me to expand!

**Draft rewrite:**
> AI coding assistants are good at some tasks and bad at others. A 2024 Google study found developers using Codex completed simple functions 55% faster, with no improvement on debugging. Mira, an engineer at a fintech startup, told me she treats it as autocomplete for boring code and reviews every line.
>
> The tools handle boilerplate well: config files, test scaffolding, repetitive refactors. They are bad at knowing when they are wrong. The productivity claims are hard to verify. Acceptance rates are not correctness, and correctness is not value.

**What makes the below so obviously AI generated?**
- The Google study and the 55% figure were not in the source. I invented them. So is Mira. This is the worst problem in the draft and it is disqualifying regardless of how the prose reads.
- The rhythm is too even. Every paragraph is a claim followed by a qualifier.
- "Acceptance rates are not correctness, and correctness is not value" is a chiasmus doing the work of an argument. It sounds like insight and asserts nothing.

**Final:**
> AI coding assistants are good at the boring parts. Boilerplate, config files, test scaffolding, the refactor you have done forty times. They are bad at knowing when they are wrong, which is a harder problem than it sounds, because the output compiles either way.
>
> The productivity numbers floating around are mostly vendor-reported and measure suggestion acceptance, not whether the suggestion was right. [Author: insert real figures if you have them. I have removed the ones I could not source.]

## If the standing standards are not loaded

This skill assumes the writing constraints are already in effect through profile preferences or a global CLAUDE.md. If neither is present, apply this compressed version during the rewrite: no em dashes, no "not X but Y" reframes, no rule-of-three padding, no significance inflation, no trailing participles, no vague attribution, no signposting or announcing the point, no filler phrases, no stacked hedges, no generic upbeat conclusions, no sign-offs or sycophancy. Active voice, concrete detail, sentence case headings, prose over bullets unless the content is genuinely a list.

## Reference

Pattern catalog derived from [Wikipedia:Signs of AI writing](https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing), maintained by WikiProject AI Cleanup. The constraint half of that catalog now lives in the standing writing standards. What remains here is the audit procedure and the patterns that need an example to be recognizable.
