import json,sqlite3,pathlib,webbrowser,threading
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
P=pathlib.Path(__file__).parent; D=P/'market.db'
def db():
 c=sqlite3.connect(D);c.execute('CREATE TABLE IF NOT EXISTS offers (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)');return c
class H(BaseHTTPRequestHandler):
 def send(self,obj,code=200):
  b=json.dumps(obj,ensure_ascii=False).encode();self.send_response(code);self.send_header('Content-Type','application/json; charset=utf-8');self.end_headers();self.wfile.write(b)
 def do_GET(self):
  if self.path=='/api':
   with db() as c:self.send([dict(json.loads(row[1]),id=row[0]) for row in c.execute('SELECT id,payload FROM offers ORDER BY id DESC')]);return
  if self.path!='/':self.send({'error':'not found'},404);return
  b=(P/'index.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(b)
 def do_POST(self):
  if self.path!='/api':self.send({'error':'not found'},404);return
  try:
   n=int(self.headers.get('Content-Length',0));assert 0<n<1000000
   x=json.loads(self.rfile.read(n));assert isinstance(x,dict) and x.get('company') and x.get('channel') and x.get('date')
   x.pop('id',None)
   with db() as c:i=c.execute('INSERT INTO offers(payload) VALUES (?)',(json.dumps(x,ensure_ascii=False),)).lastrowid
   self.send({'id':i},201)
  except Exception as e:self.send({'error':str(e)},400)
 def log_message(self,*a):pass
if __name__=='__main__':
 with db() as c:
  if c.execute('SELECT COUNT(*) FROM offers').fetchone()[0]==0:
   for x in json.loads((P/'seed.json').read_text()):c.execute('INSERT INTO offers(payload) VALUES (?)',(json.dumps(x,ensure_ascii=False),))
 print('http://127.0.0.1:8765');threading.Timer(1,lambda:webbrowser.open('http://127.0.0.1:8765')).start();ThreadingHTTPServer(('127.0.0.1',8765),H).serve_forever()
