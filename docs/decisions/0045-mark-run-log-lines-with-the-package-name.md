---
type: decision
status: accepted
authority: informative
criticality: normal
review:
  status: unreviewed
extensions:
  decision_makers: [mikejhill]
  consulted: []
  informed: []
  supersedes: []
---

# ADR-0045: Mark Run Log Lines with the Package Name

## Context and Problem Statement

[ADR-0037](0037-keep-one-log-per-run.md) marks each item's lines with its number, `[4]`. The Run screen's log uses the same mark, and nothing there says which package is 4. The number does not always match the `#` column either: that column also counts pin changes, which the log's numbers leave out. How should a line say which package it is about? This covers the log file, the Run and Summary screens, and the CLI's progress lines.

## Decision Drivers

- Any single line, wherever the log is scrolled to, says which package it is about.
- A search of the log file finds one package's lines.
- The Log and History screens still pick out one step, even when a package has two steps in a run, and still read logs from older versions.

## Considered Options

- The package's name in every mark.
- The package's ID in every mark.
- A heading before each package, and no mark on its lines.

## Decision Outcome

Chosen option: "The package's name in every mark", because it is the only one that answers the question on every line in the words the step list uses.

- On screen and in the CLI the mark is the name alone: `[Contoso Tool]`. Pin changes use it too, in place of `[Pin]`.
- In the log file the step's number stays in front, `[4 Contoso Tool]`, because the Log and History screens find a step by it. The plan at the top of the file lists the same numbers.
- A name longer than 40 characters is cut, and brackets in it become parentheses, so a mark always ends at its first `]`.
- A mark with a number alone, from an older version, is still read.

The rest of ADR-0037 stands.

### Consequences

- **Good**: A line read alone, on screen or in another program that follows the file, names its package.
- **Bad**: Lines are longer by the length of the name, so more of them wrap in a narrow terminal.
- **Bad**: A script that searches the log file for `[4]` finds nothing in new logs.

### Confirmation

`tests/unit/test_journal.py` checks the marks, long names, brackets, and older logs. `test_ux_16_run_logs_are_visible_during_and_after` checks that every line on screen names its package.

## Pros and Cons of the Options

### The package's ID in every mark

- **Good**: It is unique to the package and is what `winget` commands take.
- **Bad**: The step list shows names, and the ID of a program installed without WinGet can be a registry key that says nothing about it.

### A heading before each package, and no mark on its lines

- **Good**: The shortest lines.
- **Bad**: A step can write more lines than the log shows at once, so the heading scrolls away, and a search of the file finds only the heading.
