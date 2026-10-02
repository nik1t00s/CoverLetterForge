import app

def test_connection_error_callback_survives_exception_scope(monkeypatch):
    callbacks=[]
    results=[]
    class Window:
        def after(self, delay, callback): callbacks.append(callback)
        def _finish_links_fetch(self,*args): results.append(args)
    def fail(): raise RuntimeError("connection refused")
    monkeypatch.setattr(app,"_connect_chrome_driver",fail)
    app.CoverLetterApp._fetch_links_thread(Window(),["123"])
    callbacks[0]()
    assert "connection refused" in results[0][1][0][1]
