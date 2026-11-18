"""Feature modules. Each is a package ``app/modules/<name>/`` with, as it needs them:
``router.py`` (an ``APIRouter`` named ``router``; included under /api/v1 automatically),
``models.py`` (tables on ``app.db.base.Base``; found by Alembic and the tests automatically),
``schemas.py`` (request and response models) and ``service.py`` (the logic)."""
