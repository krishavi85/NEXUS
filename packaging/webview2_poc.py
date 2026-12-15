import json, sys, threading, http.server, os
import webview
OUT = sys.argv[1]
state = {}
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        if self.path=="/ping":
            b=b'{"pong":true}'; self.send_response(200); self.send_header("Content-Type","application/json"); self.end_headers(); self.wfile.write(b); return
        b=b"""<html><body><h1>poc</h1><script>
        async function go(){const r=await (await fetch('/ping')).json();
        let bridge=null; try{bridge=await window.pywebview.api.hello('js')}catch(e){bridge='ERR '+e}
        await fetch('/report',{method:'POST',body:JSON.stringify({http:r,bridge:bridge,ua:navigator.userAgent})});}
        window.addEventListener('pywebviewready',go);
        </script></body></html>"""
        self.send_response(200); self.send_header("Content-Type","text/html"); self.end_headers(); self.wfile.write(b)
    def do_POST(self):
        n=int(self.headers.get("Content-Length",0)); state.update(json.loads(self.rfile.read(n))); self.send_response(204); self.end_headers()
        threading.Timer(0.3, lambda: win.destroy()).start()
srv=http.server.ThreadingHTTPServer(("127.0.0.1",0),H)
threading.Thread(target=srv.serve_forever,daemon=True).start()
class Api:
    def hello(self,x): return "python saw "+x
win=webview.create_window("POC",f"http://127.0.0.1:{srv.server_address[1]}/",js_api=Api())
threading.Timer(30,lambda: win.destroy()).start()
webview.start(gui="edgechromium")
json.dump({"gui":"edgechromium","state":state,"python":sys.version,"frozen":getattr(sys,'frozen',False)},open(OUT,"w"))
srv.shutdown()
