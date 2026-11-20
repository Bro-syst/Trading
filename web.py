#!/usr/bin/env python3
"""Local-only HTTP adapter for the isolated v2 registry."""
import argparse, base64, getpass, hashlib, hmac, json, mimetypes, os, secrets, sqlite3, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import trading as t
import web_core as core
import file_service
import write_service
import web_http
import search_service
import read_service

STATIC=Path(__file__).resolve().parent/'web_static'
SESSIONS={}; ATTEMPTS=[]

def password_hash(password,salt): return hashlib.scrypt(password.encode(),salt=salt,n=2**14,r=8,p=1).hex()
def setup(root):
    path=root/'local-auth.json'
    password=getpass.getpass('Новый тестовый пароль (не менее 10 символов): ')
    t.require(len(password)>=10,'Пароль слишком короткий'); t.require(password==getpass.getpass('Повторите пароль: '),'Пароли не совпадают')
    salt=secrets.token_bytes(16); data={'salt':salt.hex(),'hash':password_hash(password,salt)}
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'w') as f: json.dump(data,f)
    os.chmod(path,0o600)

class Handler(BaseHTTPRequestHandler):
    server_version='LocalRegistry'; sys_version=''
    def log_message(self,*args): pass
    def reply(self,status,obj,headers=None):
        body=web_http.encode_json_response(obj); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff')
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(body)
    def host_ok(self): return web_http.local_host_matches(self.headers.get('Host'),self.server.server_port)
    def origin_ok(self): return web_http.local_origin_matches(self.headers.get('Origin'),self.server.server_port)
    def session(self):
        from http.cookies import SimpleCookie
        c=SimpleCookie()
        try: c.load(self.headers.get('Cookie','')); token=c['session'].value if 'session' in c else ''
        except Exception: return None
        s=SESSIONS.get(token)
        if s and s['expires']>time.time(): return s
        SESSIONS.pop(token,None); return None
    def body(self,limit=1000000):
        t.require(self.headers.get('Content-Type','').split(';')[0]=='application/json','Требуется JSON'); n=int(self.headers.get('Content-Length','0')); t.require(0<n<=limit,'Неверный размер запроса'); p=json.loads(self.rfile.read(n)); t.require(isinstance(p,dict),'Требуется объект'); return p
    def do_GET(self):
        path=urlsplit(self.path).path
        if path.startswith('/public/documents/'):
            try:
                db=core.connect(self.server.root)
                try: name,data=file_service.public_download(db,self.server.root,path[len('/public/documents/'):])
                finally: db.close()
                self.send_response(200); self.send_header('Content-Type','application/octet-stream'); self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+__import__('urllib.parse',fromlist=['quote']).quote(name,safe='')); self.send_header('Content-Length',str(len(data))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Content-Security-Policy',"default-src 'none'; sandbox"); self.end_headers(); self.wfile.write(data); return
            except (ValueError,TypeError,KeyError,sqlite3.Error,OSError,StopIteration): return self.reply(404,{'error':'Документ недоступен'})
        if not self.host_ok(): return self.reply(403,{'error':'Недопустимый адрес'})
        parsed=urlsplit(self.path); path=parsed.path; q=parse_qs(parsed.query)
        if path in ('/','/index.html','/style.css','/app.js'):
            f=STATIC/('index.html' if path=='/' else path[1:])
            if not f.is_file(): return self.send_error(404)
            data=f.read_bytes(); self.send_response(200); self.send_header('Content-Type',mimetypes.guess_type(f.name)[0] or 'application/octet-stream'); self.send_header('Content-Length',str(len(data))); self.send_header('Content-Security-Policy',"default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(data); return
        session=self.session()
        if path=='/api/session': return self.reply(200,{'authenticated':bool(session),'csrf':session['csrf'] if session else None})
        if not session: return self.reply(401,{'error':'Требуется вход'})
        try:
            db=core.connect(self.server.root)
            try:
                db.execute('BEGIN IMMEDIATE')
                if path in read_service.ROUTES or path.startswith(('/api/blocks/', '/api/messages/')):
                    result=read_service.read(db,self.server.root,path,q)
                elif path=='/api/search':
                    result=search_service.search(db,self.server.root,q)
                elif path.startswith('/api/documents/'):
                    name,data=file_service.download(db,self.server.root,int(path.split('/')[3]))
                    db.commit(); self.send_response(200); self.send_header('Content-Type','application/octet-stream'); self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+__import__('urllib.parse',fromlist=['quote']).quote(name,safe='')); self.send_header('Content-Length',str(len(data))); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers(); self.wfile.write(data); return
                else: db.rollback(); return self.reply(404,{'error':'Не найдено'})
                db.commit(); return self.reply(200,core.decorate_shares(db,result))
            finally: db.close()
        except (ValueError,TypeError,KeyError,sqlite3.Error,OSError) as e: return self.reply(409,{'error':str(e)})
    def do_POST(self):
        if urlsplit(self.path).path.startswith('/agent/'):
            import agent_api
            return agent_api.handle_post(self)
        if not self.host_ok() or not self.origin_ok(): return self.reply(403,{'error':'Недопустимый источник запроса'})
        path=urlsplit(self.path).path
        try:
            is_upload=path.startswith('/api/terms/') and path.endswith('/documents') and len(path.split('/'))==5
            p=self.body(28*1024*1024 if is_upload else 1000000)
            if path=='/api/login':
                now=time.time(); ATTEMPTS[:]=[x for x in ATTEMPTS if x>now-60]
                if len(ATTEMPTS)>=5: return self.reply(429,{'error':'Слишком много попыток; повторите позже'})
                ATTEMPTS.append(now); auth=json.loads((self.server.root/'local-auth.json').read_text()); password=p.get('password'); t.require(isinstance(password,str),'Неверный пароль')
                if not hmac.compare_digest(password_hash(password,bytes.fromhex(auth['salt'])),auth['hash']): return self.reply(401,{'error':'Неверный пароль'})
                ATTEMPTS.clear(); token=secrets.token_urlsafe(32); csrf=secrets.token_urlsafe(32); SESSIONS[token]={'csrf':csrf,'expires':now+8*3600}; return self.reply(200,{'authenticated':True,'csrf':csrf},{'Set-Cookie':f'session={token}; HttpOnly; SameSite=Strict; Path=/'})
            session=self.session()
            if not session: return self.reply(401,{'error':'Требуется вход'})
            if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),session['csrf']): return self.reply(403,{'error':'Ошибка защиты запроса'})
            if path=='/api/logout':
                from http.cookies import SimpleCookie
                c=SimpleCookie(); c.load(self.headers.get('Cookie','')); SESSIONS.pop(c['session'].value,None); return self.reply(200,{'authenticated':False},{'Set-Cookie':'session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
            db=core.connect(self.server.root)
            saved=[]
            try:
                db.execute('BEGIN IMMEDIATE')
                if write_service.matches(path):
                    result=write_service.write(db,self.server.root,path,p,saved)
                else: db.rollback(); return self.reply(404,{'error':'Не найдено'})
                db.commit(); saved.clear(); return self.reply(200,result)
            except Exception:
                db.rollback()
                for rel in saved: t.safe(self.server.root,rel).unlink(missing_ok=True)
                raise
            finally: db.close()
        except (ValueError,TypeError,KeyError,sqlite3.Error,OSError,json.JSONDecodeError) as e:
            result={'error':str(e)}
            if path.startswith('/api/blocks/') and path.endswith('/send') and self.session():
                try:
                    check=core.connect(self.server.root)
                    try:
                        bid=int(path.split('/')[3]); b=t.row(check,'blocks',bid)
                        result['current']={'block':core.block(check,self.server.root,bid),'tasks':core.queue(check,self.server.root,b['chat_id'],b['date'],False)}
                    finally: check.close()
                except (ValueError,TypeError,KeyError,sqlite3.Error,OSError): pass
            return self.reply(409,result)

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--root',required=True); parser.add_argument('--port',type=int,default=8765); parser.add_argument('--setup-password',action='store_true'); parser.add_argument('--migrate-copy',metavar='V1_DATABASE'); args=parser.parse_args()
    root=Path(args.root).expanduser().resolve()
    if args.migrate_copy: core.migrate_copy(args.migrate_copy,root); print('Создана проверенная копия экземпляра с обновлённой схемой.'); return
    t.require(root.is_dir(),'Папка экземпляра должна существовать')
    if args.setup_password: setup(root); print('Тестовый пароль установлен.'); return
    t.require((root/'local-auth.json').is_file(),'Сначала установите пароль через --setup-password'); db=core.connect(root); db.close()
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler); server.root=root; print(f'Локальный тест: http://127.0.0.1:{server.server_port}/',flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
if __name__=='__main__': main()
