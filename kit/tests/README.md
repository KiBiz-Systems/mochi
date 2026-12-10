# Script tests

One file per script: `<Script Name>.cases.json`. Create one with:

    python3 .mochi/mochi.py test --init "Script Name"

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

- `script`: the script name exactly as the file spells it.
- `file`: the file name from adk.json; leave `null` when the project has one file.
- `parameter`: text, or a JSON object (sent as JSON text; read it with `JSONGetElement ( Get ( ScriptParameter ) ; "key" )`).
- `expect` (all optional; a case with no `expect` passes if the script ran):
  - `equals`: the script result must be exactly this text.
  - `contains`: the result must contain this text.
  - `json`: for a JSON result, each `"path": value` must match (`"data.items.0.id"` reaches into objects and lists).
- `timeout`: seconds for that case.

Run one script's cases with `mochi test "Script Name"`, or every file with `mochi test --all`.
Files whose names start with `_` are examples and are skipped.

**Tests run the real script in the open file.** A script that creates, changes or deletes records will
do so. Point tests at a development copy, or write scripts that undo their own changes in a test mode.
