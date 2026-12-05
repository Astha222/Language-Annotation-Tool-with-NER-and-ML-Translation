"""Set the owner's (admin's) password back to ADMIN_PASSWORD from the settings, for when it is lost.

Startup never changes the password of an existing admin (it may have been changed in the app), so editing ADMIN_PASSWORD alone does
nothing. Run this once after editing it:

    laptop (backend folder):   python reset_admin_password.py
    server (deploy/oracle):    docker compose exec backend python reset_admin_password.py

It changes only the password of the account named by ADMIN_USERNAME, enables it and ends all its logins. Nothing else is touched.
If that account does not exist yet, it is created exactly as at startup.
"""
import os
import sys


def reset() -> tuple:
    """(exit code, message). Reads ADMIN_USERNAME and ADMIN_PASSWORD the way the server does (.env, then the environment)."""
    import main as m                                   # also creates missing tables and runs the normal admin setup once

    username = os.getenv("ADMIN_USERNAME", "").strip()
    password = os.getenv("ADMIN_PASSWORD", "")
    if not username:
        return 2, "ADMIN_USERNAME is not set, so there is no admin. Set it (and ADMIN_PASSWORD) in the settings first."
    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        return 2, "ADMIN_PASSWORD must be 8-72 bytes. Nothing was changed."
    db = m.SessionLocal()
    try:
        user = db.query(m.UserDB).filter(m.func.lower(m.UserDB.username) == username.lower()).order_by(m.UserDB.id).first()
        if user is None:
            return 1, "The admin account could not be set up; see the messages above. Nothing was changed."
        if not m._is_admin(user):
            # Somebody else registered this name before the admin existed: their password is not replaced (see seed_admin_from_env).
            return 1, (f"'{user.username}' is a normal account, not the admin, so its password was NOT changed. "
                       "Choose another ADMIN_USERNAME, or use that account's own password as ADMIN_PASSWORD.")
        user.hashed_password = m.get_password_hash(password)
        user.session_version = int(user.session_version or 0) + 1
        user.is_active = True
        user.disabled_reason = None
        db.commit()
        m._log_activity(user.id, user.username, "admin.password_reset", details="from the settings")
        return 0, f"The password of '{user.username}' is now ADMIN_PASSWORD. Every earlier login of this account has ended."
    finally:
        db.close()


if __name__ == "__main__":
    code, message = reset()
    print(message)
    sys.exit(code)
