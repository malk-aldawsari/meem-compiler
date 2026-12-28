# json

Reads a JSON file and prints it again: indented, on one line, sorted, or one part of it. A mistake is reported with its line and
column.

```sh
meem run json.me -- data.json                       # indented by two spaces
meem run json.me -- data.json --compact --sort
meem run json.me -- data.json --get users[0].name   # one part
meem run json.me -- data.json --stats               # how much of everything
meem build json.me -o json                          # an executable of its own
```

```
json: BadJson: line 3, column 9: expected ':' after the key, found '1'
```

**How it works.** A value is a tagged union (`value`), so a list of values and a map of values are ordinary lists and maps. The reader
is a set of functions that take the `scanner` with `&`.

**Limits.** Stricter than the standard in one place: a key written twice is an error. A `\u` escape is understood for control
characters, ASCII, most Latin-1 letters, Arabic letters and a few signs; any other is an error, because Meem has no function from a
code point to a character yet. The characters themselves, unescaped, are all accepted. A fraction is a 64-bit float, and so is an
integer that does not fit in 64 bits.
