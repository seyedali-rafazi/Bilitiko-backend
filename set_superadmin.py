"""CLI utility to assign a numeric role (0=Super Admin, 1=Admin, 2=User) to a user by email.

Usage:
    python set_superadmin.py user@example.com
    python set_superadmin.py user@example.com --role 1
"""

import argparse
import asyncio
import sys

from core.database import db
from models.user import User, UserRole


async def main() -> None:
    parser = argparse.ArgumentParser(description="Set user role (0=Super Admin, 1=Admin, 2=User)")
    parser.add_argument("email", help="Target user's email address")
    parser.add_argument(
        "--role",
        type=int,
        choices=[0, 1, 2],
        default=0,
        help="0 = Super Admin (default), 1 = Admin, 2 = User",
    )
    args = parser.parse_args()

    await db.connect_db()
    try:
        user = await User.find_one(User.email == args.email.strip().lower())
        if not user:
            print(f"User not found: {args.email}")
            sys.exit(1)

        user.set_role(args.role)
        await user.save()
        role_name = UserRole(args.role).name
        print(f"Updated {user.email} -> role={user.role} ({role_name})")
    finally:
        await db.close_db()


if __name__ == "__main__":
    asyncio.run(main())
