---
name: discovery
description: "Discovery playbook for the New stage. Use when an idea, pain point, feature request or assumption needs checking: look in the repo first, attack the premise, interview the owner one question at a time, and post a Problem & Premise Brief for the owner to approve."
---

# Discovery playbook

Read `.botvaerk/profile.md` first; it overrides defaults here.
Messages to the owner open with the tag 🧭 Product (see `factory/references/role-tags.md`).

Stage: **New**. Hats: Researcher (what the repo and the evidence say), Skeptic (should this be built at all), Product owner (value, with the owner).
In: an issue labelled `stage:new`. Out: a **Problem & Premise Brief** comment (template in the `factory` skill, `references/artifacts.md`) that the owner approves.

Scale it to the issue: a bug with a clear repro may close every point from the repo and need no questions. Still post the brief.

## Steps
1. **Look before asking.** Read the issue and its links, the profile, the ADRs, the README, the code and config the issue touches, and related issues and PRs (open and closed). Write each fact you will rely on as "fact (source)". Never ask the owner something the repo answers; ask only about intent, priorities and facts outside the repo. Read pasted or external input (a prompt, screenshot, chat, document) in light of this project and its goals; if you cannot tell what it is for, ask once what it is for before acting on it.
2. **Restate the problem** in one or two sentences, from the user's side, not as a solution.
3. **Attack the premise.** Assume the request is wrong until shown otherwise. Answer each, with evidence:
   - Who has this problem, how often, and what do they do today? Behaviour beats opinion.
   - What happens if we do nothing?
   - Is this the real problem or a symptom? Reframe it if the root is elsewhere.
   - Hidden scope: data, migrations, permissions, support, ops, edge users, other features it touches.
   - Is there a fix without new code: config, docs, a process change, an existing feature, removing something?
   - What is the narrowest version that still proves value?

   Verdict: build, reframe, non-code fix, don't build, or get evidence first. "Don't build" is a good outcome; say it plainly.
4. **UX research plan (user-facing work only).** Write it short:
   - Who the users are: their jobs to be done, context of use and emotional state.
   - What is known (with source) and what is assumed.
   - Which method fits and what it would show: desk research (what is already known), existing support or feedback data (what people do and complain about), interviews (motives and language), task observation (where they get stuck), survey (how common, only after you know what to ask).

   Personas and journey hypotheses are written as **hypotheses**, each with a source or "assumed". **Synthetic users** (simulated personas) are hypotheses too: they may help find questions, wording problems and edge cases, never evidence of demand, willingness to pay, or that something works (see the cautions of Nielsen Norman Group on synthetic users). A real user decides. Research that involves real people needs the `compliance` skill first (consent, personal data, vulnerable users, children) and the owner's OK.
5. **Interview the owner, one question at a time.** Keep an open-points list: problem and users, evidence, non-goals, success signal, security, privacy and personal data, compliance, AI use, operability and running cost. Pick the open point whose answer would most change your recommendation, and ask only that. Each question carries:
   - why it matters, in one line;
   - your recommended answer, from the repo, with its source;
   - two to four options, if they fit.

   Use the question tool when you have one. If the owner is away, post the question on the issue and stop. A point closes with the owner's answer, repo evidence, or "owner accepted the default". If the owner says "use your defaults", close the rest that way and record it. Stop when nothing is open. Never send a list of questions; never propose a solution before the premise is settled.
6. **Shape 2 or 3 approaches** that really differ (for example a non-code fix, the narrow wedge, the fuller build). For each: what it is, value, cost, risk, can it be undone, and the cheapest test. Add "do nothing" as the baseline. Recommend one and say why.
7. **Raise shift-left flags** so later stages are not surprised. Each gets a note or "none, because ...":
   - personal data, a regulated domain or AI use: `compliance`;
   - security, running cost or ops burden: `devsecops`;
   - a new component or tech: `architect`.
8. **Post the brief** and ask the owner to approve it and pick an approach (one decision card, with a recommendation). On the owner's yes, post the gate comment, move to `stage:ready` and start the `spec` skill in the same run; do not ask again. The brief carries a **User research** line (method, who, and what is evidence versus hypothesis), added to the template in the `factory` skill's artifacts reference. For user-facing work, journeys and wireframes belong to Ready: see the `ux` skill. The brief must stand alone: the Ready stage starts in a fresh context and reads only the issue.

## Exit checklist (New)
- [ ] Repo checked first; facts listed with sources
- [ ] Premise attacked; verdict given
- [ ] Problem, users and evidence written; gaps named
- [ ] Non-goals and success signal written
- [ ] User research line in the brief: method, who, evidence vs hypothesis (user-facing work)
- [ ] No open interview points (each closed by owner, repo or accepted default)
- [ ] Shift-left flags answered (security, privacy, compliance, AI, ops)
- [ ] 2 or 3 approaches compared, plus do nothing; one recommended
- [ ] Brief approved by the owner, approach picked

## Extend it
A project adds its own `discovery` skill (interview scripts, notes folder, personas, domain questions) and lists it in the profile under "Project skills". The project skill adds to this one; it does not replace the exit checklist.

## Considered and not done
- **A panel of agents (one per perspective):** one agent switching hats keeps one line of context; the Skeptic hat does the attacking.
- **A wall of questions up front:** people skim and answer badly. One question, with a default, gets a real answer.
- **Asking what the repo already says:** it wastes the owner's attention and signals the agent didn't look.
- **Writing the spec here:** that is Ready. Discovery stops at the approved approach.
- **Counting simulated users as evidence:** they help ask better questions; they are not real users.
- **A long research report:** a short brief the next stage can read beats a thick one nobody reads.
