"""The emails a person can turn on or off (Account > Preferences), and the check to make before
sending one.

    from app.modules.account.notifications import wants_email

    if wants_email(user, "activity"):
        enqueue(db, "email.send", {...})

Add the application's own topics to ``TOPICS``; the preferences screen lists them by itself.
Security emails a person must get (a password reset link they asked for) are not topics: they
are always sent.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.modules.users.models import User


@dataclass(frozen=True, slots=True)
class Topic:
    key: str  # stored in users.notifications
    label: str
    description: str
    default: bool  # for people who never changed it


TOPICS: tuple[Topic, ...] = (
    Topic(
        "security",
        "Security alerts",
        "A sign-in from a new browser, a changed password or ended sessions.",
        True,
    ),
    Topic(
        "activity",
        "Activity on your work",
        "When something assigned to you, or that you follow, changes.",
        True,
    ),
    Topic("digest", "Weekly summary", "One email a week with what changed.", False),
)
BY_KEY = {topic.key: topic for topic in TOPICS}


def enabled(user: User, key: str) -> bool:
    topic = BY_KEY[key]
    value = (user.notifications or {}).get(key)
    return topic.default if value is None else bool(value)


def wants_email(user: User, key: str) -> bool:
    """Whether ``user`` wants the emails of topic ``key`` (an active account only)."""
    return user.is_active and enabled(user, key)
