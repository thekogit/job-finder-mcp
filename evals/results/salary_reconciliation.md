# Salary reconciliation (fixtures)

- Date: 2026-12-23
- Command: `python -m evals.salary_reconciliation`
- Bands with board-published structured numbers: 33
- **Reconciled: 33/33**
- Per check: extracted 33/33, matches_board 33/33, consistent 33/33, round_trip 33/33
- Contract types as extracted: b2b 19, uod 1, uop 11, uz 2

Scope: this checks the arithmetic and the extraction against the board's own numbers.
It does not check gross/net or the contract type. A missing board min means the board gives
only the top of the range as structured data; the min is then read from the page, unchecked.

| Origin | Board min | Board max | Period | Cur | Contract | Reconciled | Note |
|---|---|---|---|---|---|---|---|
| solidjobs/feed.json#0 | 25200.0 | 29400.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#1 | 27300.0 | 30500.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#2 | 25200.0 | 27300.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#3 | 20200.0 | 23500.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#4 | 6000.0 | 8000.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#5 | 21000.0 | 24400.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#6 | 23500.0 | 26000.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#7 | 5200.0 | 5500.0 | month | PLN | uod | yes |  |
| solidjobs/feed.json#8 | 26000.0 | 29400.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#9 | 21000.0 | 25200.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#10 | 18500.0 | 21800.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#11 | 23000.0 | 26000.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#12 | 23500.0 | 30200.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#13 | 14500.0 | 16000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#14 | 19000.0 | 25000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#15 | 25000.0 | 30000.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#16 | 10000.0 | 13000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#17 | 10800.0 | 13500.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#18 | 6100.0 | 6300.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#19 | 6500.0 | 6500.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#20 | 9000.0 | 11000.0 | month | PLN | b2b | yes |  |
| solidjobs/feed.json#21 | 5500.0 | 5500.0 | month | PLN | uz | yes |  |
| solidjobs/feed.json#22 | 18000.0 | 22000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#23 | 11000.0 | 15000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#24 | 16000.0 | 20000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#25 | 17000.0 | 20000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#26 | 5700.0 | 5700.0 | month | PLN | uz | yes |  |
| solidjobs/feed.json#27 | 18000.0 | 25000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#28 | 10000.0 | 16000.0 | month | PLN | uop | yes |  |
| solidjobs/feed.json#29 | 22700.0 | 26000.0 | month | PLN | b2b | yes |  |
| nofluffjobs/detail_1.html | None | 27000.0 | month | PLN | b2b | yes |  |
| nofluffjobs/detail_2.html | None | 200.0 | hour | PLN | b2b | yes |  |
| nofluffjobs/detail_3.html | None | 170.0 | hour | PLN | b2b | yes |  |
