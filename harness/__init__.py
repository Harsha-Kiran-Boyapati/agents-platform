"""The harness: everything that runs an agent session.

The reference calls its whole managed runtime an "agent harness", and so do we.
Inside, the split that matters is not a directory but a dependency rule:

    step, compact, client, tools   import nothing of ours  -- the pure half
    activities, worker, workflows  import store and tools  -- the stateful half

`step()` therefore *cannot* read the database, which is what makes "everything
needed to continue is in the log" structural rather than a promise. The rule is
enforced by tests/test_platform.py rather than by the folder layout, because a
folder enforces nothing.

Only the pure half's *types* are re-exported here. Functions are reached
through their module -- `step.step(...)`, `worker.dispatch(...)` -- because a
re-exported `step` would shadow the `harness.step` submodule and silently break
anything addressing it by path, monkeypatching included. Keeping `worker` and
`activities` out of this file also keeps it free of the store and of an import
cycle through `tools`.
"""
from .client import (ContextOverflow, HarnessError, ModelRejected,  # noqa: F401
                     ModelUnavailable, ProviderError, Reply, classify)
from .tools import Registry, ToolRegistry, ToolResult               # noqa: F401
