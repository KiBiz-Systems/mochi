# mochi

**A helper kit that makes AI agents faster, cheaper and more careful when they build FileMaker solutions with Claris ADK.**

You drop one folder into your ADK project. From then on, the AI agent you work with (Claude Code, Cursor, Codex or another) can look up your solution like a searchable Database Design Report. It also keeps its sessions short, learns from its own mistakes, tests your scripts and changes schema in one step instead of several.

> mochi is a community add-on by KiBiz Systems. It is **not part of Claris ADK** and is not made or supported by Claris.

> **Status: v0.1. Built, not yet tested against live FileMaker files.** Try it on a copy or a development server first. See [Testing status](#testing-status).

---

## Contents

- [What mochi does, in one minute](#what-mochi-does-in-one-minute)
- [Why it exists](#why-it-exists)
- [Words you will see](#words-you-will-see)
- [The six parts](#the-six-parts)
- [Requirements](#requirements)
- [Install](#install)
- [A working session, start to finish](#a-working-session-start-to-finish)
- [Command reference](#command-reference)
- [Writing script tests](#writing-script-tests)
- [Settings](#settings)
- [Limitations](#limitations)
- [Testing status](#testing-status)
- [FAQ](#faq)
- [License](#license)

---

## What mochi does, in one minute

With ADK, an AI agent reads and changes your FileMaker file for you: tables, fields, scripts, layouts. mochi sits between the agent and ADK and gives the agent six things:

| Part | In FileMaker terms |
|---|---|
| **Index** | A Database Design Report the agent can query: "what uses this field?", "show me this script", "what's broken?". It's built from the live file through ADK and kept up to date automatically. |
| **Context limit** | A gauge that tells the agent (and you) when a session has grown too long and should be handed over to a fresh one. |
| **Lessons file** | A notebook of mistakes and their fixes. When an ADK change fails and a corrected version works, mochi writes down what fixed it, so the agent doesn't repeat it next time. |
| **Script tests** | Saved test runs for your scripts: "run this script with this parameter, expect this result". One command runs them all. |
| **Readable views** | Scripts, layouts and tables as plain text, the way you'd read them in Script Workspace or Manage Database. |
| **One-step changes** | Dry run, save, check the result and update the index, all in one command. |

mochi uses only ADK. It needs no XML exports, no MCP server, no plug-in and nothing added to your FileMaker file.

**Planned:** a UI module so agents can build native layouts that look like a polished HTML design, from design tokens and layout specs. See the [design](docs/ui-module.md).

---

## Why it exists

An AI agent works in small steps: read a script, make a change, check the result. **Each step is a round trip to the AI model, and every round trip sends the whole conversation so far.** In FileMaker terms, it's like a looping script that re-imports the entire found set on every pass: the work inside the loop is small, but the import grows each time.

On a real ADK build (two long sessions, about 2,000 agent steps) we measured:

- **About 75% of the cost was the model re-reading the conversation.** By the end, each step carried 400,000 to 960,000 tokens of history.
- **The FileMaker and ADK traffic itself was under 1%.** ADK was not the problem.
- The agent looked up the same ADK command help **110 times**, wrote **350+ throwaway scripts** just to read ADK's output, and **one in five** schema changes failed their dry run, often with a mistake it had already made before.
- Many steps were a debugging loop: run the script, query the data, run it again.

Each part of mochi targets one of these problems. Short sessions with a handoff note deal with the re-reading. Readable views replace the throwaway parsers. Lessons stop repeated mistakes, script tests replace the debugging loop, and the index replaces searching through raw output.

---

## Words you will see

| Word | Meaning |
|---|---|
| **Agent** | The AI assistant that runs commands for you (Claude Code, Cursor, Codex…). |
| **Session** | One conversation with the agent, from when you open it until you close it. |
| **Context** | Everything the agent is carrying in the current session: your messages, its answers, every result it has read. |
| **Token** | The unit AI models are measured and billed in; roughly three-quarters of a word. |
| **Compaction** | When a session gets very long, the agent summarizes the history to make room. Detail is lost. |
| **ADK** | Claris's Agentic Development Kit: the `adk` and `filemaker` commands that let agents read and change FileMaker files. |
| **adk.json** | The file in your project that tells ADK which FileMaker files to use and how to sign in. |
| **Ops (NDJSON)** | How ADK changes a file: a text file with one instruction per line, such as `{"op":"create:script", ...}`. |
| **Dry run** | ADK checks a batch of changes without saving anything. |
| **Hook** | A small program Claude Code runs automatically at certain moments, such as before each of your messages. |
| **CLAUDE.md / AGENTS.md** | Instruction files in your project that agents read at the start of every session. |

---

## The six parts

### 1. The index: a DDR your agent can query

**What it reads**, through ADK's read operations on the live file:
- scripts with every step
- layouts with their objects
- tables and fields with their formulas and options
- table occurrences
- relationships
- custom functions
- value lists

**What it builds** in `.mochi/index/`:
- one readable text file per object (`files/<File>/scripts/Create Invoice.md` and so on)
- `map.md`: a one-page overview of the whole solution
- `graph.json`: every link between objects. This script calls that one, this layout shows that field, this calculation uses that custom function.

**How it stays current:** ADK reports when each script, layout, custom function and field was last saved. `mochi index` re-reads only the ones that changed since last time, so after the first run a refresh is quick. `mochi apply` refreshes it after every change it makes.

**What it answers:**
- `mochi impact "Invoice::Total"`: everything that uses this field (scripts, layouts, calculations, relationships), plus what uses those.
- `mochi refs "Create Invoice"`: everything this script uses.
- `mochi check`: broken references, such as a script that calls a missing script or a calculation that names a field that no longer exists.
- `mochi find "TaxRate"`: every place that text appears.

### 2. Context limit

- **Gauge (Claude Code).** A hook checks the size of the conversation before each of your messages. Past the warning level (200,000 tokens by default) it tells the agent to finish the current task and hand over. Past the stop level (350,000) it tells the agent not to start anything new. An optional status line shows the gauge to you as well.
- **Handover.** `mochi close` refreshes the index and runs your tests. The agent then writes a short `.mochi/handoff.md`: what's done, the next step, open questions. You open a new session and `mochi start` reads the handoff back. The new session knows what it needs, without carrying the whole old conversation.
- **Why it matters.** A step in a fresh session can cost a fifth or less of the same step in a session that has run for hours.

### 3. Lessons file

When `mochi apply` fails, it remembers the failed instruction. When a corrected version of the same kind of change later works, mochi compares the two and records the difference. A lesson looks like this:

```
- 2026-03-02 (3×) search:text: "unknown key 'query' for search:text" → don't use query; use term
```

`mochi start` shows the newest lessons at the beginning of each session. `mochi apply` warns before it sends an instruction that repeats a known mistake. You can add your own with `mochi lesson "..."`. Lessons are kept in the project (`.mochi/lessons.md`), so the whole team and every agent shares them.

### 4. Script tests

You describe test runs in a small file per script: which parameter to send and what result to expect. `mochi test "Create Invoice"` runs them through ADK and prints a pass/fail table. `mochi test --all` runs every script's tests, and `mochi close` runs them before every handover. See [Writing script tests](#writing-script-tests).

### 5. Readable views

`mochi show script "Create Invoice"` prints the script as numbered, indented steps, much like Script Workspace:

```
# Script: Create Invoice ( invoiceJSON )
File: Sales · Folder: Invoices · 24 steps

   1  # Purpose: create one invoice from JSON
   2  Allow User Abort [ state: Off ]
   3  Set Error Capture [ state: On ]
   4  If [ calculation: IsEmpty ( JSONGetElement ( $json ; "customerId" ) ) ]
   5      Exit Script [ result: ... ]
   6  End If
```

The same works for `layout`, `table`, `field` (as `Table::Field`), `cf` (custom function), `relation`, `valuelist` and `to` (table occurrence). Views come from the index, so they are instant and cost no FileMaker round trip. Add `--live` to refresh from the file first.

*(The exact step options shown depend on what ADK returns; the example is illustrative.)*

### 6. One-step changes

The agent writes its ADK instructions to a file and runs `mochi apply changes.ndjson`. mochi:

1. checks each line is a valid instruction and warns about known mistakes from the lessons file
2. runs a dry run; if anything fails, it shows the error and the relevant ADK help, and stops with nothing saved
3. applies the batch; ADK saves all of it or none of it
4. reads back what was created or changed and prints one line per object
5. records a lesson if this fixed an earlier failure
6. refreshes the index

That is one step for the agent instead of three to six.

---

## Requirements

- **Claris ADK**, with your project already set up (`adk.json` exists, and `adk connect` has been run so the password is in your keychain).
- **FileMaker Pro with the solution's files open**, or the FileMaker Server reachable, the same as ADK needs.
- **Python 3.8 or later.**
  - macOS: install it from python.org or with Xcode Command Line Tools (`xcode-select --install`).
  - Windows: from python.org or the Microsoft Store.
- **Optional: Claude Code**, for the context hook, the status line and `mochi usage`. Everything else works with any agent that can run terminal commands and reads `AGENTS.md`.

---

## Install

**1. Get mochi once per computer:**

```bash
git clone https://github.com/KiBiz-Systems/mochi.git ~/mochi
```

**2. Add it to an ADK project.** In a terminal, go to your project folder (the one with `adk.json`) and run:

```bash
python3 ~/mochi/kit/mochi.py install --hooks --statusline
```

`--hooks` and `--statusline` are for Claude Code users; leave them out otherwise. On Windows use `py` instead of `python3`.

**3. Build the index**, with your FileMaker files open:

```bash
python3 .mochi/mochi.py index
```

### What install changes

| Where | What |
|---|---|
| `.mochi/` | The kit itself, your settings, lessons, handoff and tests. |
| `CLAUDE.md` | Adds one line, `@.mochi/AGENTS.mochi.md`, so Claude Code reads mochi's rules. Creates the file if needed. |
| `AGENTS.md` | Adds a short section, between `<!-- mochi -->` markers, telling any agent to read mochi's rules. |
| `.gitignore` | Keeps `.mochi/index/` and `.mochi/.state/` out of git. They are rebuilt on each computer. |
| `.claude/settings.json` | With `--hooks`: the context guard hook, shared with your team. |
| `.claude/settings.local.json` | With `--statusline`: the context gauge in your own status line. |

**Your FileMaker file is not touched.** Commit the `.mochi/` folder so your team shares lessons, tests and the handoff.

**Shortcuts:** `.mochi/mochi <command>` on macOS and Linux, `.mochi\mochi.cmd <command>` on Windows.

### Update

```bash
git -C ~/mochi pull
python3 ~/mochi/kit/mochi.py install
```

This replaces the code and keeps your lessons, tests, handoff and settings.

### Uninstall

```bash
python3 .mochi/mochi.py uninstall
```

This removes mochi's lines from `CLAUDE.md`, `AGENTS.md` and the Claude Code settings. Then delete the `.mochi` folder if you don't want its lessons and tests.

---

## A working session, start to finish

You don't need to type the commands yourself; the agent runs them. You only need to know the rhythm:

1. **Open a new session and give it one task:**
   > *"Add a discount field to invoices and use it in the invoice total. Done when the total includes the discount and the Create Invoice tests pass."*
2. The agent runs `mochi start`, reads the handoff and lessons, then `mochi impact "Invoice::Total"` to see what depends on the total.
3. It writes the changes and runs `mochi apply`, then reads its work back with `mochi show`.
4. It adds a test case and runs `mochi test "Create Invoice"`.
5. It runs `mochi close`, updates the handoff and tells you it's done.
6. **For the next task, open a new session.**

### Prompts that work well

- **Say what "done" means:** "Done when…". Without it the agent keeps polishing.
- **Give your decisions up front.** Each question the agent has to stop and ask costs a round trip at full conversation size.
- **When something is wrong, say what you saw, what you expected and where** (layout, record, steps). "Try again" makes the agent guess.
- **Put "and commit" in the same message as the last instruction**, not as a separate turn.
- **Keep design discussion and building in separate sessions.** Bring the decisions into the building session as a short list.

---

## Command reference

Run as `python3 .mochi/mochi.py <command>`. Every command keeps its output short; add `--full-output` to see everything. The full output of the last run is always in `.mochi/.state/last/`.

| Command | What it does |
|---|---|
| `start ["task"]` | Shows the handoff, the newest lessons, index status and the working rules. With a task, writes it at the top of the handoff. |
| `close` | Refreshes the index, runs all tests and reminds the agent to update the handoff. `--no-tests`, `--no-index` to skip. |
| `index` | Builds or refreshes the index; only changed objects are re-read. `--file NAME` for one file, `--full` to re-read everything. |
| `show KIND NAME` | Readable view. KIND is `script`, `layout`, `table`, `field` (as `Table::Field`), `cf`, `relation`, `valuelist` or `to`. `--live` refreshes first; `--start`/`--lines` to page through long ones. |
| `find TEXT` | Searches the index. `--live` searches the open file with ADK's own text search instead. |
| `refs NAME` | What NAME uses. |
| `impact NAME` | What uses NAME, two levels deep (`--depth 1` for direct only). If a name is ambiguous, prefix it: `script:`, `layout:`, `field:`, `table:`, `to:`, `cf:`, `valuelist:`, `relation:`. |
| `check` | Broken references and things to check by hand. `--level error` for errors only. Exits with 1 if there are errors. |
| `apply FILE.ndjson` | Dry run, apply, read back, record lessons and refresh the index. `--file NAME` picks the file when there are several. `--no-dry-run` to skip the dry run. |
| `lesson "text"` | Adds a lesson by hand. |
| `test "Script"` | Runs that script's test cases. `--all` for every script; `--init "Script"` creates a cases file. |
| `usage` | Claude Code only: where this project's tokens went, per session, with tips. `--sessions N`. |
| `install` / `uninstall` | See [Install](#install). |
| *anything else* | Passed straight to `adk`, so `mochi script run …` works too. |

---

## Writing script tests

Create a cases file with `mochi test --init "Create Invoice ( invoiceJSON )"`, then edit `.mochi/tests/Create Invoice ( invoiceJSON ).cases.json`:

```json
{
  "script": "Create Invoice ( invoiceJSON )",
  "file": null,
  "cases": [
    { "name": "creates an invoice", "parameter": { "customerId": "C-1", "amount": 120 },
      "expect": { "json": { "errorCode": 0 } } },
    { "name": "refuses a missing customer", "parameter": { "amount": 120 },
      "expect": { "json": { "errorCode": -1 } } }
  ]
}
```

| Key | Meaning |
|---|---|
| `script` | The script name exactly as it appears in the file. |
| `file` | The file name from `adk.json`; `null` when the project has one file. |
| `parameter` | Text, or a JSON object. An object is sent as JSON text; read it with `JSONGetElement ( Get ( ScriptParameter ) ; "customerId" )`. |
| `expect.equals` | The script result must be exactly this text. |
| `expect.contains` | The result must contain this text. |
| `expect.json` | For a JSON result: each `"path": value` must match. Paths reach into objects and lists: `"data.items.0.id"`. |
| `timeout` | Seconds for that case. |

A case with no `expect` passes if the script ran. The `errorCode` examples assume your scripts return JSON with an `errorCode` key; use whatever your scripts return.

> **Tests run the real script in the open file.** A script that creates, changes or deletes records will really do so. Run tests against a development copy, or give your scripts a test mode that undoes its own changes.

---

## Settings

`.mochi/mochi.json`:

| Key | Default | Meaning |
|---|---|---|
| `contextWarnTokens` | `200000` | Conversation size at which the agent is told to finish up and hand over. |
| `contextStopTokens` | `350000` | Size at which the agent is told not to start new work. |
| `maxOutputLines` | `40` | Most lines a command prints (the rest goes to `.mochi/.state/last/`). |
| `showLines` | `200` | Most lines `show` and `start` print. |
| `lessonsShown` | `15` | How many lessons `start` shows. |
| `files` | `null` | Index only these files from `adk.json`, for example `["Sales", "Sales_Data"]`. `null` means all. |
| `dynamicPatterns` | `[]` | Teach the index your own conventions for names chosen at run time. See below. |

### dynamicPatterns

Some solutions choose a script or layout by name at run time, for example from a JSON map in a dispatcher script. The index can't follow those on its own. If your convention is predictable, describe it with a regular expression; its first group is the name:

```json
"dynamicPatterns": [
  { "label": "dispatcher map", "kind": "script", "regex": "\"script\"\\s*:\\s*\"([^\"]+)\"" }
]
```

`kind` is `script`, `layout` or `field`. Matches become links in the graph, and names that don't exist are reported by `mochi check`.

---

## Limitations

### What it can read, and what it can't

| Reads (through ADK) | Does not read |
|---|---|
| Scripts and every step | Record data (only script tests touch data, by running scripts) |
| Layouts and the objects ADK returns for them | Accounts, privilege sets and extended privileges (not indexed in v0.1) |
| Tables, fields, formulas and field options | Themes and styles, custom menus |
| Table occurrences and relationships | Web viewer app source code (JavaScript) |
| Custom functions and value lists | FileMaker Server schedules, plug-in internals |

mochi sees exactly what ADK returns. If an ADK version returns less for a layout object type, mochi indexes less.

### How accurate the links are

The index finds links **by name**, from the text ADK returns. It doesn't use FileMaker's internal IDs.

- **Usually right** for: Perform Script with a chosen script, Go to Layout, Set Field, fields on layouts, button scripts, `Table::Field` in calculations, custom function calls, and relationship keys.
- **May miss** field names with spaces or special characters, unless they are written in the `${…}` form.
- **May wrongly link** text that only looks like a reference, such as `Table::Field` inside a comment or a quoted string.
- **Can't follow** names built at run time: Perform Script or Go to Layout by calculation, Set Field By Name, `GetField`, `Evaluate`, and names inside `ExecuteSQL` text. These are listed by `mochi check` as things to check by hand. Use [dynamicPatterns](#dynamicpatterns) for your own conventions.

Treat `mochi impact` as a strong first list, not a guarantee, especially before deleting anything.

### Size and speed

- **Speed depends on the number of objects, not records.** A million-record table indexes as fast as an empty one.
- **The first index reads every object** in one batch per file. A similar script took 10–13 seconds for about 1,200 objects on a locally hosted file; mochi itself has not been timed yet. Solutions with thousands of scripts and layouts may take minutes the first time. After that, only changed objects are re-read.
- **Over a slow or distant network** each read takes longer, as it does for ADK.
- **Disk:** the cache (`.mochi/index/cache.json`) can reach tens of MB for very large solutions, mostly layout detail. It is not committed to git.
- **`map.md` can be large** for big solutions. Agents are told to search it, not read it whole.

### Script tests

- They run real scripts on the open file, with real side effects (see the warning in [Writing script tests](#writing-script-tests)).
- ADK answers a script call within 60 seconds. Longer scripts should record their outcome in the file and be checked separately.
- Scripts that open dialogs or wait for a user will hang until they time out.

### Lessons

- Lessons are learned only from changes made through `mochi apply`. Changes made by hand or by other commands aren't seen.
- A lesson can be wrong, for example when a later success had a different cause. Delete wrong ones from `.mochi/lessons.json`.

### Agents and platforms

- The context hook, the status line and `mochi usage` are **Claude Code only**. In other agents, the same rules come from `AGENTS.md`, without the automatic gauge.
- The hook command uses `$CLAUDE_PROJECT_DIR`; on Windows this has not been tested.
- mochi was written against **ADK 0.18**. A later ADK may change what it returns, which could need a mochi update.

---

## Testing status

v0.1 has been written but **not yet tested against live files**. Planned checks:

- [ ] Every command against a real multi-file solution, including one error case each
- [ ] Install on a second, different solution, to make sure nothing assumes one project's conventions
- [ ] Windows: paths, the `mochi.cmd` shortcut, the hook command
- [ ] Before and after: the same tasks done with and without mochi, compared with `mochi usage`

Please report problems as GitHub issues, with the command, what you expected and what happened.

---

## FAQ

**Do I need KiBuild MCP, an MCP server or XML exports?**
No. mochi reads the live file through ADK. It is a plain folder of Python scripts, so it works with any agent that can run terminal commands.

**Does mochi change my FileMaker file?**
Only when you (or your agent) run `mochi apply`, which applies exactly the instructions given, and `mochi test`, which runs your scripts. Everything else only reads.

**Does it send my data anywhere?**
mochi makes no network calls of its own. It talks to FileMaker through ADK on your machine. The agent sends what it reads to its AI provider, exactly as it would without mochi.

**Can I use it without an AI agent?**
Yes. Every command is an ordinary terminal command. `show`, `impact` and `check` are handy on their own.

**Does it replace ADK?**
No. It calls `adk` and `filemaker` for everything. Any command mochi doesn't know is passed straight to `adk`.

**Where do passwords go?**
Nowhere new. mochi signs in exactly as `adk.json` and your keychain already do for ADK. It never asks for, stores or prints a password.

---

## License

MIT. See [LICENSE](LICENSE).
