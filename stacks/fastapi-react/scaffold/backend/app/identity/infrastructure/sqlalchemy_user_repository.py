# @trace scaffold:identity
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.identity.domain.login_id import LoginId
from app.identity.domain.user import User
from app.identity.infrastructure.orm import UserRecord


def to_domain(record: UserRecord) -> User:
    return User(
        id=record.id,
        login_id=LoginId.of(record.login_id),
        password_hash=record.password_hash,
        roles=tuple(r for r in record.roles.split(",") if r),
        active=record.active,
    )


class SqlAlchemyUserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def find_by_login_id(self, login_id: LoginId) -> User | None:
        record = self._session.scalar(
            select(UserRecord).where(UserRecord.login_id == login_id.value)
        )
        return to_domain(record) if record else None

    def find_by_id(self, user_id: str) -> User | None:
        record = self._session.get(UserRecord, user_id)
        return to_domain(record) if record else None

    def save(self, user: User) -> None:
        self._session.merge(
            UserRecord(
                id=user.id,
                login_id=user.login_id.value,
                password_hash=user.password_hash,
                roles=",".join(user.roles),
                active=user.active,
            )
        )
        self._session.flush()
