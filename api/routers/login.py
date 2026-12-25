"""HTTP Basic logins, any user name: APP_PASSWORD for the app, UPDATE_PASSWORD to change the live schedule."""
import os
import secrets

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials


def login(variable: str, realm: str):
    def check(given: HTTPBasicCredentials = Depends(HTTPBasic(realm=realm))):
        password = os.getenv(variable)
        if not password:
            raise HTTPException(status_code=503, detail=f"Set {variable} first.")
        if not secrets.compare_digest(given.password.encode(), password.encode()):
            raise HTTPException(status_code=401, detail="Wrong password.", headers={"WWW-Authenticate": f'Basic realm="{realm}"'})
    return check
