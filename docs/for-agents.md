# gdai quick reference for agents

Use `gdai -p DIR …` or run from a Godot project. Only run trusted projects. Loading assets can execute code. Default stdout is a single JSON object. Check exit status and `ok`. Use `gdai schema GROUP` for signatures and `gdai schema scene` for operation keys. Avoid loading the full manual.

1. Start with `gdai project info`, `gdai project tree --glob '*.tscn' --limit 8` or `gdai find SYMBOL --glob '*.gd'`. Page with `--offset NEXT` only when needed.
2. Use `gdai script outline FILE --kind func` then `gdai script read FILE --symbol NAME`. Edit gameplay code with a focused source patch. Look up engine members with `gdai api TYPE --member methods --search TEXT`.
3. Read saved nodes with `gdai scene inspect FILE --at . --depth 2 --props position`. Use `gdai node get FILE PATH` for property names. The root path is `.`. Prefer `gdai probe --scene FILE --frames 10 --at PATH --props visible` for dynamically spawned nodes.
4. Batch edits with `gdai scene apply FILE @ops.json --if-hash HASH --dry-run`. Use the file hash from inspection. Drop `--dry-run` to commit. Re-read affected values and review the diff. Avoid disk edits while the editor has unsaved changes. Live changes use `editor set` and a separate `editor save`.
5. Run `gdai import` when dependencies change. Use `gdai check FILE.gd`, `gdai test list` and `gdai test NAME --log PATH`. Get structured, project-specific results via `gdai task list` and `gdai task NAME`. User arguments follow `--`.
6. Discover actions with `gdai input list`. Reuse `--inputs @events.json` for `probe`, `screenshot OUT.png` and `record OUT.mp4`. Use `gdai compare A.png B.png --max-ratio 0.01` to gate visual changes.

Operations are ordered. JSON arguments accept inline JSON, `@file` or `-` for stdin. Assets are project-relative. External JSON, logs and output paths are relative to the shell.

```json
[{"op":"add","type":"Node2D","name":"Anchor"},{"op":"set","path":"Anchor","props":{"position":[8,12]}}]
```

```json
[{"frame":1,"action":"ui_accept","pressed":true},{"frame":2,"action":"ui_accept","pressed":false}]
```

For multiple time points use one `probe --at-frames 5,15,60 --props state,position.x`. For a sequence with assertions use `scenario run @plan.json`. For long traces use `trace --props position --frames 600 --summary`. Prefer `capture sheet` or `capture keyframes` before opening videos. To reduce JSON use `--fields`, `--max-items`, `--max-bytes` and `--save-result`. Before edits in a non-Git project use `project snapshot`, then `check --affected` or `test --affected`. Read [automation](automation.md) only as needed.

On code 2 fix input, on 3 check `gdai doctor` or editor availability, on 4 inspect diagnostics and the relevant log excerpt, on 5 re-read the changed asset and rebuild the operation list. After an editor timeout verify its state before retrying. Keep raw logs and media out of the model context until needed.
