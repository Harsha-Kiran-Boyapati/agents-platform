"""Prefixed ids, mirroring the reference: agent_, sesn_, sthr_, sevt_."""
import uuid


def _mk(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:22]}"


def agent() -> str:   return _mk("agent")
def session() -> str: return _mk("sesn")
def thread() -> str:  return _mk("sthr")
def event() -> str:   return _mk("sevt")
