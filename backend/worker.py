import argparse, asyncio, json, sys, threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.service import Service

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--profile-dir',required=True);parser.add_argument('--legacy-dir');args=parser.parse_args()
    sys.stdin.reconfigure(encoding='utf-8');sys.stdout.reconfigure(encoding='utf-8');lock=threading.Lock()
    def send(value):
        with lock:
            try:print(json.dumps(value,ensure_ascii=False,allow_nan=False),flush=True)
            except OSError:pass
    loop=asyncio.new_event_loop();thread=threading.Thread(target=loop.run_forever);thread.start();service=Service(args.profile_dir,args.legacy_dir,send)
    try:
        for line in sys.stdin:
            request=None
            try:
                request=json.loads(line);result=asyncio.run_coroutine_threadsafe(service.handle(request['method'],request.get('params')),loop).result(25);send(dict(id=request['id'],result=result))
                if request['method']=='shutdown':break
            except Exception as error:send(dict(id=request.get('id') if isinstance(request,dict) else None,error=str(error)))
    finally:
        asyncio.run_coroutine_threadsafe(service.handle('shutdown'),loop).result(20)
        # Close any streaming response iterators before stopping their event loop.
        asyncio.run_coroutine_threadsafe(loop.shutdown_asyncgens(),loop).result(20)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(10)
        loop.close()

if __name__=='__main__':main()
