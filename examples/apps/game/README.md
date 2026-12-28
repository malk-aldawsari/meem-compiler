# keeper

You keep a lighthouse for three nights. Ships come in from the right through fog; the harbour is the gap on the left. A ship in the
light sees: it steers around the rocks and toward the harbour. A ship in the dark goes where the current takes it. Oil is short, the
fog closes again over what you saw, and a small letter is only where a ship *was*.

```sh
meem run keeper.me                # with colours
meem run keeper.me -- --seed 7    # the same sea every time
meem run keeper.me -- --plain     # no colours
```

Each turn, say where the lamp shines: `4` lights row 4 for 1 oil, `w 4` lights rows 3 to 5 for 3 oil, and Enter keeps it dark for
nothing. `q` leaves.

```
Night 1   oil 27   ships still out 3
      ''''',,,,,'''''-----,,,,,,  the current: ' up  , down  - still
 3 #  ░░░░░░░░░░░░░░░░░░░░░░░░░░
 4  = ···················^······
 5  = ···^··················A···
 6  = ··························
 7 #  ░░░░░░░░░░░░░░░░░░░░░░░░░░
```
