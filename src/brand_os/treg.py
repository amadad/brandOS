"""Call a Treg catalog endpoint. Treg holds the keys and the bill."""

from __future__ import annotations

import json
import subprocess


class TregError(RuntimeError):
    pass


def call(endpoint: str, *, query: dict | None = None, data: dict | None = None, wait=False):
    """Return the provider's answer and the price in micro-dollars.

    With wait, stay until a slow task finishes. Its price is not reported, so it returns zero.
    """
    command = ["treg", "--json", "call", endpoint]
    for name, value in (query or {}).items():
        command += ["--query", f"{name}={value}"]
    if wait:
        command.append("--await")
    if data is not None:
        command += ["--method", "POST", "--data", "@-"]
    body = json.dumps(data) if data is not None else ""
    try:
        done = subprocess.run(
            command, input=body, capture_output=True, text=True, timeout=300 if wait else 120
        )
    except FileNotFoundError as error:
        raise TregError("treg is not installed. See https://treg.to") from error
    except subprocess.TimeoutExpired as error:
        raise TregError("treg timed out") from error
    if done.returncode:
        raise TregError((done.stderr or done.stdout).strip()[:300])
    try:
        answer = json.loads(done.stdout)
        if wait:  # A finished task comes back bare, without its price
            return answer, 0
        return answer["result"], answer["_treg"].get("charged_micro") or 0
    except (json.JSONDecodeError, KeyError) as error:
        raise TregError(f"unexpected answer: {done.stdout[:200]}") from error
