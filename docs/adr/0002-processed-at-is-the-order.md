---
status: accepted
---

# `processed_at` is the order; there is no sequence column

Events are ordered by `processed_at`, a timestamp clamped to increase by at
least one microsecond per event within a session, so it is a sequence number
wearing a timestamp. A `seq` column and a `turn_id` both existed in earlier
drafts and were removed once live observation showed the reference needs
neither: one of them encoded a concept ("turn") that does not exist.

The trade was one column against a monotonicity requirement, and the
requirement is enforced by `UNIQUE (session_id, processed_at)`. That constraint
rejects concurrent writers rather than ordering them, so the write path retries
on collision — ADR-0008. The claim here is unchanged and deliberately so: the
order is **total per session**, not merely per thread, because `read_for_model`
slices on it and cursor pagination keys on it.
