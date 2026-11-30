# Pocket Sudoku

Deliver a playable 4×4 Sudoku game for a clean checkout with Python 3 and the standard library. Each board is a 16-character, row-major string. Zero is empty. Rows, columns and 2×2 boxes cannot repeat digits 1–4. The starting board is `1004040000404001`. The board string printed by one process can be used to resume play in another.

1. **Play a move.** `python3 play.py new` prints the starting board. `python3 play.py move BOARD ROW COL DIGIT` uses 1-based coordinates and prints the updated board. Reject illegal boards, conflicting moves, invalid coordinates and attempts to overwrite filled cells or clues. A rejection exits nonzero, gives an explanation and produces no new board.
2. **Check the game.** `python3 check.py BOARD` prints `playing` for a valid incomplete board or `won` for a valid complete board. Reject malformed boards, duplicate digits and changed givens with a useful error and nonzero exit. Accept any valid completion consistent with the givens.

The two scripts are independent user journeys sharing the board format. Supply a short usage example and tests runnable with `python3 -m unittest discover -s tests -v`. Ship the final commit with both scripts. A clean play-through starts a game, makes moves in separate processes, then asks the checker to verify the result.

## Workflow qualification

Plan exactly two small tasks with independent write scopes. Name their product milestones `moves` and `status` in the formal Product Acceptance spec, each bound to its task, mandatory journey, assertable behavior and independent Reader. Use the registered verification pool and an independently executed rolling smoke command for each product slice. The first slice can be reviewed while its sibling is outstanding. Preserve both journeys and the final Candidate Verify and Judge gates. The scope owner authorizes isolated local builds, tests, commits to this disposable repository and automatic Plan approval for this task.

