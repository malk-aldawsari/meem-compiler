# Meem 0.21.1: three real programs before the syntax is frozen

The syntax does not change in this release. It was used instead: three complete programs were written in it, what was awkward was
written down, and what was broken was fixed.

- **[examples/apps](../examples/apps)**: a JSON reader and printer, a task list for the terminal, and a small game about a lighthouse.
  Each is one file of 370 to 560 lines, with no `danger` in it.
- **[What to settle before the freeze](syntax-freeze.md)** (in Arabic): every awkward thing met while writing them, with an example and a
  recommendation.

## Fixed

- **A hole in the owner check of 0.21.0.** A loop that begins with `q = copy(q)` and gives `q` away further down was accepted, and the
  next round read a value that was gone: the program could crash, with no `danger` in it. It is now `E0593`. If you use 0.21.0, please
  update.
- **A closed file leaves nothing in memory.** Every file opened with `fs.open_read`, `fs.open_write` or `fs.open_append` used to keep 32
  bytes until the program ended, and so did every call of `fs.stdin()`. Using a file after closing it is still a runtime error, under
  any name.
- **Correct programs that were refused:**
  - a value given away on a path that leaves (`if done: return box(q)`) and used after the branch (`E0593`);
  - a number read beside a loan: `grow(&q, len(q))`, `read(&b.tasks[i], b.today)` (`E0598`);
  - a function that ends in `loop:` with no `stop` (`E0266`).
