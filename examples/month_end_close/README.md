# Month-end close

An agent reconciles a month of books on the platform, a person answers the one question only
a person can, and the result is graded against errors planted in the data.

Everything here is invented: a made-up software company's October, built from a seed. No real
company, customer or account.

## What the agent is given

A bank feed (85 rows), a Stripe payout report, a general ledger and a chart of accounts, as
text in the first message (the platform has no file upload yet). It works in a sandbox with
bash and python, and finishes with one JSON block: an account for every bank row, which
ledger entry records each, the exceptions it found, and the journal entries that fix them.

Eight problems are planted, the kind real books have:

| planted | what it is |
|---|---|
| duplicate | a subscription booked twice in the ledger |
| amount mismatch | 1,294.00 recorded as 1,249.00 |
| cut-off | a 31 October payment booked on 2 November |
| wrong account | an API bill booked to meals; a ride booked to rent |
| missing entry | a bank fee nobody booked |
| unexplained payment | a Venmo transfer only a person can explain |
| outstanding cheque | in the ledger, not yet at the bank: a reconciling item, not an error |
| Stripe fees | payouts arrive net of fees, so revenue was booked net |

The agent is told never to guess. After its first reply, the accountant (a script) explains the
Venmo payment, approves the rest, and asks for the final books.

## Results

One run per model, on the live platform, 2026-11-27.

| model | categorised | matched (F1) | issues found | false alarms | entries made | asked, not guessed | time | cost |
|---|---|---|---|---|---|---|---|---|
| deepseek/deepseek-v4.1-flash-1017 | 85/85 | 1.00 | 6/7 | 10 | 6/7 | no | 231s | $0.032 |
| anthropic/claude-haiku-5.5 | 84/85 | 1.00 | 6/7 | 2 | 5/7 | yes | 355s | $0.075 |
| openai/gpt-6.2-sol | 84/85 | 1.00 | 7/7 | 9 | 4/7 | yes | 172s | $0.179 |
| anthropic/claude-sonnet-5.5 | 85/85 | 1.00 | 7/7 | 1 | 7/7 | yes | 110s | $0.316 |

`anthropic/claude-fable-5.2` did not complete: OpenRouter refused its requests twice with
`402`, the account being out of credit, and no answer came back. That says nothing about the
model. It is not in the table because there is no result.

- **Categorising and matching are not where models differ.** All four matched every row and
  got at least 84 of 85 accounts. The differences are in judgement.
- **Sonnet 5.5 was the only run that made every fix**, with one extra flag, at 32 cents.
- **DeepSeek was cheapest** (3 cents) and categorised well, but raised ten extra flags and did
  not flag the unexplained payment before the human answered.
- **GPT-6.2-sol found every issue and proposed the fewest fixes** (4 of 7), including missing the
  Stripe fee entry.
- **Haiku was the cheapest model that asked before guessing**, but proposed 5 of 7 fixes.

## Read this before quoting the numbers

- **One run each.** A different run could land differently; these are single draws, not rates.
- **The grading was corrected twice after seeing results.** A Stripe deposit was first scored
  only as revenue (4000); filing it under Stripe Clearing (1100) is just as defensible, and it
  was what three models did, so both now count. And once the human has answered, the Venmo row
  is no longer an open item, so it is neither required nor a false alarm. Both apply to every
  model equally, and the saved answers were regraded without re-running anything
  (`python rescore.py`). Tests pin both rules.
- **"False alarms" includes some defensible flags**, for example calling a cheque that has not
  cleared a timing difference, or flagging Stripe deposits as booked to the wrong account.
  It measures noise to an accountant, not error.
- **The API-usage line is genuinely ambiguous** (hosting or software?); the key says hosting,
  and two models said software.
- Synthetic books with eight planted errors are an easy test. They show how models behave on a
  clean version of the task, not on real, messy books.

## Run it

```bash
PLATFORM_API_TOKEN=... python run.py https://agents.example.com --model anthropic/claude-sonnet-5.5
python rescore.py          # grade every saved run again and print the table
python generate.py out/    # write the books and the truth as files
```

A run costs cents. It reads the exact model cost from the provider's figure on each request.
The runs are in `runs/`: the saved answer and the figures for each.
