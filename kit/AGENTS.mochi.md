# mochi: rules for the agent

This project uses **mochi**, a helper kit on top of Claris ADK. Run it as
`python3 .mochi/mochi.py <command>` (Windows: `py .mochi\mochi.py <command>`); below, `mochi <command>` means that.
Its output is short on purpose; the full output of the last run of each command is in `.mochi/.state/last/`.

## Start and end of a session
- First thing in every session: `mochi start`. Read the handoff, the lessons and the index status it prints.
- One task per session. When the task is done, or a `[mochi]` note says the conversation is long:
  run `mochi close`, update `.mochi/handoff.md` (done, next step, open questions; under about 60 lines),
  and tell the user to start a new session.
- Don't check usage limits over and over; the `[mochi]` note does that for you.

## Reading the solution
- Read an object with `mochi show script|layout|table|field|cf|relation|valuelist|to "<name>"`.
  Don't write your own parser for ADK's raw output.
- Search with `mochi find "<text>"`. On a large solution, don't read `.mochi/index/map.md` whole.
- Before you rename, delete, or change the parameters or result of anything, run `mochi impact "<name>"`
  and update everything it lists. Check the run-time references it mentions by hand.
- If the index looks out of date, run `mochi index` (it re-reads only what changed).

## Changing the solution
- Write the ADK ops (one JSON op per line) to a scratch file, then run
  `mochi apply <file> --file <name from adk.json>`. It does the dry run, applies, reads the result back
  and refreshes the index in one step. Don't run separate dry-run, apply and read commands.
- If it fails, nothing was saved. Read the error and the ADK help it prints, fix the ops, and run
  `mochi apply` again. Run `filemaker help` yourself only if that wasn't enough.
- mochi records a lesson when a failed op later works. Follow the lessons shown by `mochi start`.
  Add your own with `mochi lesson "<what to do differently>"`.

## Testing
- For each script you write or change, keep cases in `.mochi/tests/<Script Name>.cases.json`
  (`mochi test --init "<Script Name>"` creates one), with at least one error case.
- Run `mochi test "<Script Name>"` while working and `mochi test --all` before you finish.
- Tests run the real script in the open file. Don't add cases that change real data unless the user agreed.

## Keeping the conversation small
- Chain related shell steps into one command, and pipe long output through `head`.
- Prefer one check at the end over many small checks along the way.

## Never
- Never ask for, type or store passwords. ADK and mochi sign in with the keychain.
