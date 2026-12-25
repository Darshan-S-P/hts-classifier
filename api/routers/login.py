"""HTTP Basic logins, any user name: APP_PASSWORD for the app, UPDATE_PASSWORD to change the live schedule.
Wrong passwords are counted for each address in the database, because every server of the host sees only a part of them."""
import os
import secrets
import threading
import time
from functools import lru_cache
from ipaddress import ip_network
from typing import Tuple

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import text

from ..database.database import engine

TRIES, MINUTES = 10, 15
_few = threading.Semaphore(3)  # a flood of logins must not take all connections the database allows
_blocked = {}  # address -> until when: refused without asking the database


@lru_cache(maxsize=1)
def create_table():
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('login_failure'))"))  # two servers can start at once
        conn.execute(text("CREATE TABLE IF NOT EXISTS login_failure (address text NOT NULL, at timestamptz NOT NULL DEFAULT now())"))
        conn.execute(text("ALTER TABLE login_failure ENABLE ROW LEVEL SECURITY"))  # closed to Supabase's public API


def address_of(request: Request) -> str:
    # only Vercel overwrites this header, anywhere else the caller could write what it likes
    address = request.headers.get("x-real-ip", "") if os.getenv("VERCEL") else request.client.host if request.client else ""
    return str(ip_network(f"{address}/64", strict=False)) if ":" in address else address  # one IPv6 user has a whole /64


def attempt(address: str, guess: bool) -> Tuple[int, int]:
    """(seconds to wait, 0 while the address may try; tries left). A guess is counted."""
    with _few:
        if (left := _blocked.get(address, 0) - time.time()) > 0:
            return int(left) + 1, 0
        create_table()
        with engine.begin() as conn:
            who = {"a": address}
            conn.execute(text("SELECT pg_advisory_xact_lock(hashtext(:a))"), who)  # guesses sent at the same time wait for each other
            failures, left = conn.execute(text(f"""
                SELECT count(*), extract(epoch FROM min(at) + interval '{MINUTES} minutes' - now()) FROM login_failure
                WHERE address = :a AND at > now() - interval '{MINUTES} minutes'
            """), who).one()
            if failures < TRIES:
                if guess:
                    conn.execute(text(f"DELETE FROM login_failure WHERE at < now() - interval '{MINUTES} minutes'"))
                    conn.execute(text("INSERT INTO login_failure (address) VALUES (:a)"), who)
                return 0, TRIES - failures - bool(guess)
        if len(_blocked) > 10000:
            _blocked.clear()
        _blocked[address] = time.time() + float(left)
        return int(left) + 1, 0


def login(variable: str, realm: str):
    def check(request: Request, given: HTTPBasicCredentials = Depends(HTTPBasic(realm=realm))):
        password = os.getenv(variable)
        if not password:
            raise HTTPException(status_code=503, detail=f"Set {variable} first.")
        same = lambda other: secrets.compare_digest(given.password.encode(), other.encode())
        right = same(password)
        # browsers also send the password of one page to the other page: that is no guess
        guess = not right and given.password and not any(same(os.getenv(v) or "") for v in ("APP_PASSWORD", "UPDATE_PASSWORD"))
        wait, tries = attempt(address_of(request), guess)
        if wait > 0:  # the right password too, or a guess would show that it is right
            raise HTTPException(status_code=429, detail=f"Too many wrong passwords. Try again in {wait // 60 + 1} minutes.", headers={"Retry-After": str(wait)})
        if not right:
            raise HTTPException(status_code=401, detail="Wrong password." + (f" {tries} tries left." if guess else ""), headers={"WWW-Authenticate": f'Basic realm="{realm}"'})
    return check
