"""API routers in mount order."""

from .auth import router as auth_router
from .data import router as data_router
from .finance import router as finance_router
from .governance import router as governance_router
from .io import router as io_router
from .io import webhook_router
from .ops import health_router
from .ops import router as ops_router

ROUTERS = [health_router, auth_router, data_router, governance_router, finance_router, ops_router, io_router,
           webhook_router]
