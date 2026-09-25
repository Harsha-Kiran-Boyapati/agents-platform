---
status: accepted, with a known defect — see ADR-0008
---

# `processed_at` is the order; there is no sequence column

Events are ordered by `processed_at`, a timestamp clamped to increase by at
least one microsecond per event within a session, so it is a sequence number
wearing a timestamp. A `seq` column and a `turn_id` both existed in earlier
drafts and were removed once live observation showed the reference needs
neither: one of them encoded a concept ("turn") that does not exist.

The trade was one column against a monotonicity requirement, and the
requirement is enforced by `UNIQUE (session_id, processed_at)`. That
constraint turns out to reject concurrent writers rather than order them,
which ADR-0008 addresses — ordering was always correct, availability was not.
