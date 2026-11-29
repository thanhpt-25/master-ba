"""Shared route dependencies: the project store and the role a route needs (spec 23 section 2).

Under `/api/projects/{pid}` a role is the user's project role; elsewhere it is the global role.
"""

from typing import Annotated

from fastapi import Depends

from masterba.api.auth import User
from masterba.api.deps import current_user, project_store, require_role
from masterba.trace_store import ProjectStore

Store = Annotated[ProjectStore, Depends(project_store)]

# As `dependencies=[...]` on a route that does not need the user object.
Viewer = Depends(require_role("viewer"))
Approver = Depends(require_role("approver"))
Admin = Depends(require_role("admin"))

# As a parameter type when the route needs the user.
Me = Annotated[User, Depends(current_user)]  # any signed-in user
ViewerUser = Annotated[User, Viewer]
Signed = Annotated[User, Approver]  # an approver signs what the route records
AdminUser = Annotated[User, Admin]
