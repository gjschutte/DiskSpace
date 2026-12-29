---
name: commit-format
description: The standard commit message format for this repository (Conventional Commits). Use whenever writing, rewording or checking a commit message, including when the user just asks to commit.
---

# Commit format

This skill only describes the message. Commit or push only when the user asks for it.

```
<type>(<scope>): <summary>

<body>

<footer>
```

## Subject line

- Use the imperative, start in lower case and leave out the final full stop: `add`, not `Added` or `adds`. Names keep their capitals.
- Keep the whole line within 72 characters.
- Say what changes for the user or developer, not which files were edited.

| Type | Use for |
| --- | --- |
| `feat` | new behaviour that a user can notice |
| `fix` | a bug fix |
| `perf` | the same behaviour, but faster or with less memory |
| `refactor` | a code change that alters no behaviour |
| `test` | only tests |
| `docs` | only documentation, such as the README or CLAUDE.md |
| `style` | only code formatting; a change to how the page looks is `feat` or `fix` |
| `chore` | everything else, such as project settings and Claude Code files |

The scope is optional. Use one when the change sits in a single area, and leave it out otherwise:

- `scanner`: scanning and the folder tree
- `server`: the HTTP server and its API
- `types`: file types, including the matching list and colours in the page
- `ui`: the page in `diskspace/static/`
- `claude`: agents, skills and hooks in `.claude/`

## Body

Leave the body out when the subject says enough. Otherwise put a blank line after the subject, wrap at 72 characters, and explain why the change was needed and what was wrong before. Use a `-` list only for several separate points.

## Footer

- For a breaking change, put `!` before the colon and add `BREAKING CHANGE: <what to do about it>`.
- Refer to an issue with `Closes #12`.
- When Claude helped, end with the `Co-Authored-By` line from the current session's attribution instructions.

## One change per commit

If the subject needs "and", or two types fit equally well, suggest splitting the commit. Tests and documentation that belong to a fix or feature go in the same commit, under `fix` or `feat`.

Merge commits keep the message that GitHub gives them. Do not reword older commits to match this format.

## Examples

```
docs: add MIT licence
```

```
fix(scanner): skip iCloud folders that are not downloaded

Listing such a folder makes macOS download it, so a scan could fill
the disk it was measuring.
```

```
chore(claude): add a read-only code-reviewer agent
```
