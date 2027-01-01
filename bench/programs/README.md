# Fifteen programs, each in Meem and in C

Small real programs, of 250 to 750 lines each, written to try the language on ordinary work. Each folder holds the program (`main.me` and its modules), the same program in C (`ref.c`), and what makes its
input (`gen.py`, `plan.py`). The two versions print the same output for the same input, and the script fails when they do not.

```sh
python3 bench/programs/run.py --meem path/to/meem          # all of them, five times each: about ten minutes
python3 bench/programs/run.py --meem path/to/meem bank     # one of them
```

It needs `gcc` and Python. Inputs are made from fixed seeds and removed after each measurement.

| Program | What it does | Open first |
|---|---|---|
| `bank` | accounts in several units, transfers, batches, undo and redo | `table.me`: a map that tells each change of it, with `take` |
| `compress` | Huffman packing and unpacking of a binary file | `codes.me`: arrays of numbers in structs |
| `csvreport` | reads sales in CSV and adds them up | `csv.me` |
| `game` | an arena where units and shots point at each other, and die | `world.me`: `collections.Slots` and its handles |
| `inventory` | a store room with orders, in whole transactions | `stock.me` |
| `invoice` | invoices and taxes in whole cents | `money.me` |
| `jsonquery` | reads JSON and answers a query on it | `json.me`: an enum that holds itself through a list and a map |
| `kvstore` | a store of keys and values on the disk, with a checked log | `store.me` |
| `loganalyzer` | counts what the log of a server says | `entry.me` |
| `router` | the shortest and the quickest way on a map | `route.me` |
| `rules` | a small language for the rules of a business | `tree.me` |
| `scheduler` | orders tasks that wait for each other, and finds circles | `plan.me` |
| `search` | indexes texts, and ranks them for a query | `rank.me` |
| `sheet` | a sheet of cells with formulas | `cells.me` |
| `tree` | a tree of files that is moved, removed and taken back | `branches.me` |

`shared/` has what several of them use: a heap, CRC-32 and a UTF-8 check.
