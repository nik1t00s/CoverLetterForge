"""Регрессия прежней потери ошибки подключения в отложенном обработчике."""
import asyncio
from backend.service import Service
from backend import browser

def test_connection_error_survives_async_operation(tmp_path,monkeypatch):
    async def fail(client):raise RuntimeError('connection refused')
    monkeypatch.setattr(browser,'ready',fail)
    service=Service(tmp_path)
    async def scenario():
        await service.handle('links',dict(text='https://hh.ru/vacancy/123'))
        await service.task
        assert not service.busy
        assert 'connection refused' in service.message
    asyncio.run(scenario())
