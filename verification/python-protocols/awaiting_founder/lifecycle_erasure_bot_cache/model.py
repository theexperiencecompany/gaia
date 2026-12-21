"""Erasing an account leaves nothing that still names or authenticates the user.

Rules: (1) once an account is erased, no bot request authenticates as it; (2) once erased, no cached
copy of the user (the bot-auth cache entry holds their name and email) is left in Redis.
Why: an erasure request promises the personal data is gone, and the script's verification sweep
says Redis is CLEAN.

Code, one atomic step each (apps/api/app/):
  bot_request  core/bot_auth_middleware.py:158 _authenticate_platform: cached user wins (:162); else
               resolve_bot_user (the users row) and SET bot_user:<platform>:<id> for 10 minutes (:171)
  erase        scripts/delete_user_account.py:107 _redis_user_keys sweeps only keys containing the
               uid, after the users row and its bot sessions are deleted (:230-236)
"""

row_exists = True
cache = False
erased = False
authenticated_after_erase = False


def bot_request() -> None:
    global cache, authenticated_after_erase
    if cache:
        authenticated_after_erase = authenticated_after_erase or erased
        return
    if row_exists:
        cache = True


def erase() -> None:
    global row_exists, erased
    if erased:
        return
    row_exists = False
    erased = True


def erased_never_authenticates() -> bool:
    return not authenticated_after_erase


def no_cached_copy_after_erasure() -> bool:
    return not (erased and cache)
