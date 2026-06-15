from . import charts, connect, portfolio, settings

# settings — последним: в нём фоллбэк @router.message() ловит всё необработанное.
routers = [connect.router, portfolio.router, charts.router, settings.router]

__all__ = ["routers"]
