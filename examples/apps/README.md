# Three small programs

Complete programs in Meem, each in one file of 300 to 600 lines, with no `danger` and nothing to install. A list that grows is written `dynlist`, and there is not one `free`: memory goes back by itself.

| Program | What it is |
|---|---|
| [json](json/) | reads JSON, says exactly where it is wrong, and prints it again |
| [tasks](tasks/) | a task list for the terminal, kept in a text file |
| [game](game/) | *keeper*: a lighthouse, ships in the fog, and little oil |

They run in the compiler's tests (`tests/test_apps.py`): a recorded session of each, with the memory tracker on, and the same
session with the built executable. What was awkward to write is in [docs/syntax-freeze.md](../../docs/syntax-freeze.md).
