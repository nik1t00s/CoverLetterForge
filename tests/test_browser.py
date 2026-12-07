import asyncio,json
from contextlib import asynccontextmanager
import pytest
from backend import browser

class Response:
    def __init__(self,data):self.data=data
    def raise_for_status(self):pass
    def json(self):return self.data

class Client:
    def __init__(self):self.closed=[];self.created=[]
    async def put(self,url):self.created.append(url);return Response(dict(id='owned-target',webSocketDebuggerUrl='ws://127.0.0.1:9222/devtools/page/owned-target'))
    async def get(self,url):self.closed.append(url);return Response({})

def configure(monkeypatch,result):
    class Websocket:
        async def send(self,message):self.id=json.loads(message)['id']
        async def recv(self):return json.dumps(dict(id=self.id,result=dict(result=dict(value=result))))
    @asynccontextmanager
    async def connect(*args,**kwargs):yield Websocket()
    monkeypatch.setattr(browser,'connect',connect)
    real_sleep=asyncio.sleep
    async def fast_sleep(_):await real_sleep(0)
    monkeypatch.setattr(browser.asyncio,'sleep',fast_sleep)

def test_success_closes_only_owned_target_and_cleans_text(monkeypatch):
    configure(monkeypatch,dict(text='Аналитик\n'+('Задачи и требования. '*15)+'\nЗадайте вопрос работодателю\nЧужой блок'));client=Client();text=asyncio.run(browser.fetch_vacancy(client,'123'))
    assert 'Чужой блок' not in text
    assert client.created==['http://127.0.0.1:9222/json/new?https://hh.ru/vacancy/123']
    assert client.closed==['http://127.0.0.1:9222/json/close/owned-target']

def test_captcha_keeps_owned_tab_for_manual_check(monkeypatch):
    configure(monkeypatch,dict(blocked=True));client=Client()
    with pytest.raises(ValueError,match='оставлена открытой'):asyncio.run(browser.fetch_vacancy(client,'123'))
    assert not client.closed

def test_archived_closes_only_owned_tab(monkeypatch):
    configure(monkeypatch,dict(notFound=True));client=Client()
    with pytest.raises(ValueError,match='архиве'):asyncio.run(browser.fetch_vacancy(client,'123'))
    assert client.closed==['http://127.0.0.1:9222/json/close/owned-target']

def test_cancel_closes_created_tab_without_closing_browser(monkeypatch):
    class Websocket:
        async def send(self,message):pass
        async def recv(self):await asyncio.sleep(100)
    @asynccontextmanager
    async def connect(*args,**kwargs):yield Websocket()
    monkeypatch.setattr(browser,'connect',connect);client=Client()
    async def scenario():
        task=asyncio.create_task(browser.fetch_vacancy(client,'123'));await asyncio.sleep(.6);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
    asyncio.run(scenario());assert client.closed==['http://127.0.0.1:9222/json/close/owned-target']
