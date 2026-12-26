# Meem 0.20.3: tools contract 4

A release for editors and other tools. The language gets one fix and no new syntax.

- **Tools contract 4**: symbols (`meem --symbols`), checking a library (`meem --check --library`), a fuller `--list-module`,
  builtin signatures in the language's syntax, the standard errors, and `files` and `imports` that survive errors. What breaks a
  reader of contract 3, and every field, is in [handbook/tools/contract-4.md](handbook/tools/contract-4.md).
- **Fixed**: `case module.Enum.member(field)` in a `match` on an imported tagged union was the error `E0138` on the bound name. The
  qualified form now works as it does in an expression, for a generic enum too, and a wrong module or enum name in it is
  reported at its own position.
- **The handbook is in English** ([handbook/README.md](handbook/README.md)), except the older migration guides. Its code blocks
  are labelled `meem`, `output` and `error`.
