# tasks

A task list for the terminal. It is kept in `tasks.txt`, one task on a line, which you can read and put under version control.

```sh
meem build tasks.me -o tasks
./tasks add "write the report" --due 2027-01-03 --high --tag work
./tasks add buy milk --due friday
./tasks list            # late ones first, then by date and priority
./tasks list milk       # those with this word; '#work' for a tag
./tasks done 2
./tasks                 # a prompt with the same commands; 'help' lists them
```

```
  2 [ ] buy milk  - in 4 days
  1 [ ] ! write the report #work  - in 6 days
```

A date is `2027-01-03`, `today`, `tomorrow`, a day of the week, or `+5`. `$TASKS_FILE` names another file.

**Limits.** The file is written over in place, not replaced in one step, and two programs changing it at once would lose one of the
changes.
