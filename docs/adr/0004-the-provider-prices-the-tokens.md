# The provider prices the tokens, and cost is recorded at emit time

OpenRouter returns the USD it charged for each request, so we record that
number on `span.model_request_end` — as a *string*, because it arrives as
`7.3e-06` and money round-tripped through binary floating point stops adding
up — along with the `generation_id` that lets our sum be reconciled against
their invoice rather than trusted.

There is no rates table. One would be a second, staler answer to a question
the response already answers: wrong after any price change, and wrong the
moment routing sends a request to a provider we did not predict. It would also
have to model cache-write versus cache-read multipliers per model, which is
arithmetic the provider has already done.

Cost is recorded when the event is emitted and never recomputed on read. If it
were computed from token counts at read time, every historical session's cost
would silently change when a model repriced, and a budget that was respected
would become one that was breached. A failed call is charged whatever the
provider charged for it; whether a consumer absorbs our retries is an
invoice-time decision, taken against an honest log.
