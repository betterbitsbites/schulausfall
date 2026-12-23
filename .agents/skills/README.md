# Skills

One folder per skill, in the open [Agent Skills](https://agentskills.io/specification) format.
Edit skills only here, then run `python3 harness/sync.py`; it copies them to `.claude/skills/`.

`<skill-name>/SKILL.md`:

```markdown
---
name: skill-name            # same as the folder; a-z, 0-9, hyphens
description: What the skill does and when to use it.
license: Apache-2.0         # optional
compatibility: Requires git and bash   # optional
metadata:                   # optional
  version: "1.0"
allowed-tools: Read Bash(git:*)        # optional, support differs between tools
---

Instructions in Markdown.
```

Only these six fields are allowed because other fields work in one tool only.
