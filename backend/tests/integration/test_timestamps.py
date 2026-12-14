from app.agent.state.repository import TaskRepository, task_to_dict
from app.core.events import EventBus


async def test_api_timestamps_are_timezone_aware(db):
    """SQLite drops tz info; API timestamps must still carry an explicit UTC offset."""
    repo = TaskRepository(db, EventBus())
    row = await repo.create("x", {})
    fetched = task_to_dict(await repo.get(row.id))
    assert fetched["created_at"].endswith("+00:00"), fetched["created_at"]
