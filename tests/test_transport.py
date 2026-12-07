import asyncio,json,threading,time
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import pytest
from backend.transport import chat,available_models

@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            self.send_response(200);self.end_headers();self.wfile.write(b'{"data":[{"id":"test"},{"id":"test"}]}')
        def do_POST(self):
            data=json.loads(self.rfile.read(int(self.headers['Content-Length'])));model=data['model'];self.server.requests.append(data)
            if model=='http-error':self.send_response(500);self.end_headers();return
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            if model=='wait':time.sleep(.8);return
            if model=='bad-json':self.wfile.write(b'data: {bad}\n\n');return
            if model=='api-error':self.wfile.write(b'data: {"error":{"message":"test api error"}}\n\n');return
            content='' if model=='empty' else 'Здравствуйте, тестовый кандидат!'
            line=('data:'+json.dumps({'choices':[{'delta':{'content':content},'finish_reason':None}]},ensure_ascii=False)+'\r\n\r\n').encode('utf-8')
            try:
                for value in line:self.wfile.write(bytes([value]));self.wfile.flush()
                if model=='truncated':return
                self.wfile.write(('data: '+json.dumps({'choices':[{'delta':{},'finish_reason':'length' if model=='length' else 'stop'}]})+'\n\ndata: [DONE]\n\n').encode());self.wfile.flush()
            except (BrokenPipeError,ConnectionResetError):pass
    http=ThreadingHTTPServer(('127.0.0.1',0),Handler);http.daemon_threads=True;http.requests=[];thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
    yield f'http://127.0.0.1:{http.server_port}/v1',http
    http.shutdown();http.server_close();thread.join(2)

def test_real_stream_utf8_and_no_space_after_data(server):
    endpoint,http=server;pieces=[];result=asyncio.run(chat(endpoint,[dict(role='user',content='Обезличенный тест')],'test',pieces.append));assert result=='Здравствуйте, тестовый кандидат!' and pieces[-1]==result;assert http.requests[0]['stream'] is True;assert set(http.requests[0])=={'model','messages','stream'}

@pytest.mark.parametrize('model',['length','truncated','empty','bad-json','api-error','http-error'])
def test_stream_failures_are_not_success(server,model):
    with pytest.raises(Exception):asyncio.run(chat(server[0],[] ,model,lambda value:None))

def test_cancel_during_prefill_finishes_without_waiting(server):
    async def scenario():
        task=asyncio.create_task(chat(server[0],[],'wait',lambda value:None));await asyncio.sleep(.1);start=time.monotonic();task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert time.monotonic()-start<.5
    asyncio.run(scenario())

def test_model_list_is_explicit_deduplicated(server):assert asyncio.run(available_models(server[0]))==['test']
