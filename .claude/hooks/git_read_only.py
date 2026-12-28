"""Hook for the code-reviewer agent: allow only git commands that read.

Claude Code passes the Bash call as JSON on stdin. Exit code 2 blocks the call
and shows stderr to the agent.
"""

import json
import shlex
import sys

SUBCOMMANDS = {
    "blame", "diff", "log", "ls-files", "merge-base", "rev-parse", "show", "status",
}
# These write a file or run another program.
FORBIDDEN_OPTIONS = ("--output", "--ext-diff", "--textconv")
# Characters the shell could use to chain, redirect or expand into something
# this check does not see. Refused even inside quotes, to keep the check simple.
SHELL_CHARACTERS = set(";&|<>`$(){}*?[]\n\r")


def problem(command):
    """Return why the command is refused, or None if it is allowed."""
    if SHELL_CHARACTERS & set(command):
        return "pipes, redirects, wildcards, braces and other shell syntax are not allowed"
    words = shlex.split(command)
    if len(words) < 2 or words[0] != "git" or words[1] not in SUBCOMMANDS:
        return "only these are allowed: git " + ", ".join(sorted(SUBCOMMANDS))
    for word in words[2:]:
        name = word.split("=")[0]
        # Git accepts shortened long options, such as --outp for --output.
        if len(name) > 2 and any(option.startswith(name) for option in FORBIDDEN_OPTIONS):
            return f"option {name} is not allowed"
    return None


def main():
    try:
        reason = problem(json.load(sys.stdin)["tool_input"]["command"])
    except Exception as error:  # Block whatever cannot be checked.
        reason = f"could not check the command ({error})"
    if reason:
        print(f"Blocked, this agent is read-only: {reason}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
