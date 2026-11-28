"""Duba's single-host review service. Media files are outside the web root."""
import hashlib
import hmac
import json
import math
import os
import secrets
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DUBA_DATA", ROOT / "private")).resolve()
DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
app = FastAPI(docs_url=None, redoc_url=None)
LIMIT = 64 * 1024 * 1024


@contextmanager
def database():
    db = sqlite3.connect(DATA / "duba.sqlite", timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


with database() as db:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, salt BLOB, password BLOB,
      role TEXT DEFAULT 'creator', qualified INTEGER DEFAULT 0, apples INTEGER DEFAULT 100 CHECK(apples>=0));
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT REFERENCES users, expires REAL);
    CREATE TABLE IF NOT EXISTS videos(id TEXT PRIMARY KEY, owner TEXT REFERENCES users, title TEXT,
      file TEXT, mime TEXT, duration REAL, visibility TEXT, status TEXT DEFAULT 'pending', rev INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, video TEXT REFERENCES videos, rev INTEGER,
      actor TEXT REFERENCES users, outcome TEXT, reason TEXT, policy TEXT DEFAULT 'forest-v1', stamp TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, video TEXT REFERENCES videos, actor TEXT REFERENCES users,
      body TEXT, at REAL, stamp INTEGER DEFAULT (unixepoch()));
    CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY, video TEXT REFERENCES videos, actor TEXT REFERENCES users,
      kind TEXT, reason TEXT, rev INTEGER, closed INTEGER DEFAULT 0, UNIQUE(video,actor,kind,rev));
    """)


@app.middleware("http")
async def guard(request, call_next):
    if request.method == "POST" and request.headers.get("x-duba") != "1":
        return JSONResponse({"detail":"請從肚巴影音頁面提交。"}, 403)
    response = await call_next(request)
    response.headers.update({"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff",
                             "Referrer-Policy":"same-origin","X-Frame-Options":"SAMEORIGIN"})
    return response


def identity(db, request, required=True):
    token = hashlib.sha256(request.cookies.get("duba", "").encode()).hexdigest()
    user = db.execute("SELECT u.* FROM users u JOIN sessions s USING(name) WHERE token=? AND expires>?",
                      (token,time.time())).fetchone()
    if required and not user:
        raise HTTPException(401,"請先登入。")
    return user


class Credentials(BaseModel):
    name: str = Field(min_length=2,max_length=40)
    password: str = Field(min_length=10,max_length=128)


def digest(password, salt):
    return hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1)


@app.post("/api/account/{action}")
def account(action: Literal["login","register"], data: Credentials, request:Request, response:Response):
    name = data.name.strip()
    if len(name)<2:
        raise HTTPException(422,"帳號至少需要兩個字元。")
    with database() as db:
        if action=="register":
            salt = secrets.token_bytes(16)
            try:
                db.execute("INSERT INTO users(name,salt,password) VALUES(?,?,?)",(name,salt,digest(data.password,salt)))
            except sqlite3.IntegrityError:
                raise HTTPException(409,"帳號已使用。")
        user = db.execute("SELECT * FROM users WHERE name=?",(name,)).fetchone()
        candidate = digest(data.password,user["salt"] if user else bytes(16))
        if not user or not hmac.compare_digest(candidate,user["password"]):
            raise HTTPException(401,"請確認帳號與密碼。")
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),name,time.time()+86400))
        response.set_cookie("duba",token,httponly=True,samesite="strict",secure=request.url.scheme=="https",max_age=86400)
    return {"name":name}


@app.post("/api/logout")
def logout(request:Request,response:Response):
    with database() as db:
        db.execute("DELETE FROM sessions WHERE token=?",(hashlib.sha256(request.cookies.get("duba","").encode()).hexdigest(),))
    response.delete_cookie("duba")
    return {}


@app.get("/api/me")
def me(request:Request):
    with database() as db:
        u=identity(db,request,False)
        return {k:u[k] for k in ("name","role","apples","qualified")} if u else {}


PUBLIC = "status='approved' AND visibility='public'"
COLS = "id,owner,title,duration,visibility,status,rev"


def video(db, key, user):
    row=db.execute("SELECT * FROM videos WHERE id=?",(key,)).fetchone()
    if row and (row["status"]=="approved" and row["visibility"]=="public" or
                user and (user["name"]==row["owner"] or user["role"] in ("reviewer","senior"))):
        return row
    raise HTTPException(404,"影片尚未公開或不存在。")


@app.get("/api/catalog/{section}")
def catalog(section:Literal["public","studio","review"], request:Request):
    with database() as db:
        condition, params=PUBLIC,()
        if section!="public":
            user=identity(db,request)
            condition,params="owner=?",(user["name"],)
            if section=="review":
                if user["role"] not in ("reviewer","senior"):
                    raise HTTPException(403,"需要審核權限。")
                condition,params="1=1",()
        return [dict(row) for row in db.execute(f"SELECT {COLS} FROM videos WHERE {condition} ORDER BY rowid DESC",params)]


def event(db,key,rev,user,outcome,reason):
    db.execute("INSERT INTO events(video,rev,actor,outcome,reason) VALUES(?,?,?,?,?)",
               (key,rev,user,outcome,reason))


@app.post("/api/upload")
async def upload(request:Request,title:str= "",visibility:Literal["public","private"]="public"):
    title=title.strip()
    if not 1<=len(title)<=120:
        raise HTTPException(422,"請輸入 1 至 120 字的標題。")
    with database() as db:
        owner=identity(db,request)["name"]
    key=secrets.token_hex(16)
    path=DATA/key
    try:
        total=0
        with path.open("xb") as file:
            async for chunk in request.stream():
                total+=len(chunk)
                if total>LIMIT:
                    raise HTTPException(413,"影片超過 64 MiB。")
                file.write(chunk)
        # Only standalone containers. Never enable playlist or network protocols.
        from starlette.concurrency import run_in_threadpool
        result=await run_in_threadpool(subprocess.run,["ffprobe","-v","error","-protocol_whitelist","file",
            "-format_whitelist","mov,matroska,webm","-select_streams","v:0","-show_entries",
            "stream=width,height:format=duration,format_name","-of","json",str(path)],capture_output=True,timeout=12)
        info=json.loads(result.stdout or b"{}")
        duration=float(info.get("format",{}).get("duration",0))
        if result.returncode or not info.get("streams") or not math.isfinite(duration) or duration<=0:
            raise HTTPException(422,"無法讀取影片軌或片長，請使用 MP4 或 WebM。")
        mime="video/mp4" if "mov" in info["format"]["format_name"] else "video/webm"
        with database() as db:
            db.execute("INSERT INTO videos(id,owner,title,file,mime,duration,visibility) VALUES(?,?,?,?,?,?,?)",
                       (key,owner,title,key,mime,duration,visibility))
            event(db,key,1,owner,"pending","投稿已送審")
        return {"id":key}
    except (ValueError,subprocess.TimeoutExpired):
        path.unlink(missing_ok=True)
        raise HTTPException(422,"影片解析失敗，請重新匯出。")
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@app.get("/media/{key}")
def media(key:str,request:Request):
    with database() as db:
        row=video(db,key,identity(db,request,False))
        return FileResponse(DATA/row["file"],media_type=row["mime"])


@app.get("/api/video/{key}")
def metadata(key:str,request:Request):
    with database() as db:
        u=identity(db,request,False)
        row=video(db,key,u)
        result={k:row[k] for k in COLS.split(",")}
        result["notes"]=[dict(n) for n in db.execute("SELECT body AS text,at FROM notes WHERE video=? ORDER BY at,id",(key,))]
        if u and (u["name"]==row["owner"] or u["role"]!="creator"):
            result["history"]=[dict(n) for n in db.execute("SELECT rev,outcome,reason,stamp,policy FROM events WHERE video=? ORDER BY id",(key,))]
        return result


class Action(BaseModel):
    rev:int = Field(ge=1)
    reason:str = Field(min_length=1,max_length=600)
    action:Literal["approved","changes","rejected","report","dismiss","removed","appeal","restore","uphold","resubmit"]


@app.post("/api/video/{key}/action")
def decide(key:str,data:Action,request:Request):
    reason=data.reason.strip()
    if not reason:
        raise HTTPException(422,"請填寫具體理由。")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        u=identity(db,request)
        row=video(db,key,u)
        owner=row["owner"]==u["name"]
        old=row["status"]
        act=data.action
        if row["rev"]!=data.rev:
            raise HTTPException(409,"案件已有更新，請重新載入。")
        if act in ("report","appeal"):
            if act=="appeal" and (not owner or old not in ("removed","rejected")):
                raise HTTPException(403,"目前無法申訴。")
            if act=="report" and (old!="approved" or row["visibility"]!="public"):
                raise HTTPException(409,"限公開作品接受檢舉。")
            db.execute("INSERT OR IGNORE INTO tickets(video,actor,kind,reason,rev) VALUES(?,?,?,?,?)",
                       (key,u["name"],act,reason,data.rev))
            return {"status":old}
        if act=="resubmit":
            if not owner or old!="changes" or len(reason)>120:
                raise HTTPException(409,"僅能修改已退回的標題，最多 120 字。")
            db.execute("UPDATE videos SET title=? WHERE id=?",(reason,key))
            new="pending"
        else:
            if u["role"] not in ("reviewer","senior") or owner:
                raise HTTPException(403,"需要獨立審核人員。")
            new=act
            if act in ("restore","uphold","removed","dismiss"):
                appeal=act in ("restore","uphold")
                kind="appeal" if appeal else "report"
                if appeal:
                    last=db.execute("SELECT actor FROM events WHERE video=? ORDER BY id DESC LIMIT 1",(key,)).fetchone()
                    if u["role"]!="senior" or last["actor"]==u["name"]:
                        raise HTTPException(403,"請交由另一位資深審核員複審。")
                changed=db.execute("UPDATE tickets SET closed=1 WHERE video=? AND rev=? AND kind=? AND closed=0",
                                   (key,data.rev,kind)).rowcount
                if not changed:
                    raise HTTPException(409,"沒有對應的待處理案件。")
                new={"restore":"approved","uphold":old,"removed":"removed","dismiss":old}[act]
            elif old!="pending":
                raise HTTPException(409,"案件已處理。")
        db.execute("UPDATE videos SET status=?,rev=rev+1 WHERE id=?",(new,key))
        event(db,key,data.rev+1,u["name"],act,reason)
        return {"status":new}


@app.get("/api/tickets")
def tickets(request:Request):
    with database() as db:
        u=identity(db,request)
        if u["role"]=="creator":
            raise HTTPException(403,"需要審核權限。")
        return [dict(r) for r in db.execute("SELECT video,kind,reason FROM tickets WHERE closed=0 ORDER BY id")]


@app.get("/api/inbox")
def inbox(request:Request):
    with database() as db:
        user=identity(db,request)
        return [dict(r) for r in db.execute("""SELECT e.video,v.title,e.outcome,e.reason,e.stamp
            FROM events e JOIN videos v ON e.video=v.id WHERE v.owner=? ORDER BY e.id DESC""",(user["name"],))]


@app.post("/api/quiz")
def quiz(answers:list[int],request:Request):
    with database() as db:
        user=identity(db,request)
        if answers!=[0,1,0,1,0]:
            raise HTTPException(422,"請再次核對森林入門測驗答案。")
        db.execute("UPDATE users SET qualified=1 WHERE name=?",(user["name"],))
        return {"qualified":True}


class Note(BaseModel):
    text:str=Field(min_length=1,max_length=80)
    at:float=Field(ge=0,allow_inf_nan=False)


@app.post("/api/video/{key}/notes")
def note(key:str,data:Note,request:Request):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        user=identity(db,request)
        row=video(db,key,user)
        if not user["qualified"] or row["status"]!="approved" or row["visibility"]!="public":
            raise HTTPException(403,"需通過測驗並在公開作品發送。")
        if data.at>row["duration"] or not data.text.strip():
            raise HTTPException(422,"請檢查文字及時間。")
        if db.execute("SELECT 1 FROM notes WHERE actor=? AND stamp>unixepoch()-2",(user["name"],)).fetchone():
            raise HTTPException(429,"請稍候再發送。")
        db.execute("INSERT INTO notes(video,actor,body,at) VALUES(?,?,?,?)",(key,user["name"],data.text.strip(),data.at))
        return {"text":data.text.strip(),"at":data.at}


@app.get("/")
def home():
    return FileResponse(ROOT/"forest.html")


@app.get("/player")
def player():
    return FileResponse(ROOT/"index.html")


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("account")
    parser.add_argument("role",choices=["creator","reviewer","senior"])
    args=parser.parse_args()
    with database() as db:
        if not db.execute("UPDATE users SET role=? WHERE name=?",(args.role,args.account)).rowcount:
            parser.error("Register the account first.")

@app.get("/forest.js")
def client():
    return FileResponse(ROOT/"forest.js",media_type="text/javascript")

@app.get("/corners.js")
def corners():
    return FileResponse(ROOT/"corners.js",media_type="text/javascript")

@app.get("/corners.html")
def geometry():
    return FileResponse(ROOT/"corners.html")

with database() as db:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS gifts(actor TEXT REFERENCES users, request_id TEXT,video TEXT REFERENCES videos,
      PRIMARY KEY(actor,request_id));
    CREATE TABLE IF NOT EXISTS reactions(actor TEXT REFERENCES users,video TEXT REFERENCES videos,
      kind TEXT, PRIMARY KEY(actor,video,kind));
    CREATE TABLE IF NOT EXISTS comments(id INTEGER PRIMARY KEY,actor TEXT REFERENCES users,video TEXT REFERENCES videos,body TEXT);
    """)


class Interaction(BaseModel):
    kind: Literal["gift","like","save","comment"]
    request_id: str = Field(default="",max_length=64)
    enabled: bool = True
    text: str = Field(default="",max_length=500)


@app.get("/api/video/{key}/social")
def social(key:str,request:Request):
    with database() as db:
        u=identity(db,request,False)
        video(db,key,u)
        return {"comments":[dict(r) for r in db.execute("SELECT actor,body FROM comments WHERE video=? ORDER BY id",(key,))],
                "mine":[r[0] for r in db.execute("SELECT kind FROM reactions WHERE video=? AND actor=?",(key,u["name"] if u else ""))]}


@app.post("/api/video/{key}/social")
def interact(key:str,data:Interaction,request:Request):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        u=identity(db,request)
        row=video(db,key,u)
        if row["status"]!="approved" or row["visibility"]!="public":
            raise HTTPException(409,"僅能在公開影片互動。")
        actor=u["name"]
        if data.kind=="gift":
            if row["owner"]==actor or not data.request_id:
                raise HTTPException(422,"請選擇其他創作者的作品投餵。")
            inserted=db.execute("INSERT OR IGNORE INTO gifts VALUES(?,?,?)",(actor,data.request_id,key)).rowcount
            if inserted:
                if not db.execute("UPDATE users SET apples=apples-1 WHERE apples>0 AND name=?",(actor,)).rowcount:
                    raise HTTPException(409,"背包裡已經沒有蘋果。")
                db.execute("UPDATE users SET apples=apples+1 WHERE name=?",(row["owner"],))
        elif data.kind=="comment":
            if not data.text.strip():
                raise HTTPException(422,"請填寫留言。")
            db.execute("INSERT INTO comments(actor,video,body) VALUES(?,?,?)",(actor,key,data.text.strip()))
        elif data.enabled:
            db.execute("INSERT OR IGNORE INTO reactions VALUES(?,?,?)",(actor,key,data.kind))
        else:
            db.execute("DELETE FROM reactions WHERE actor=? AND video=? AND kind=?",(actor,key,data.kind))
        return {"ok":True}

with database() as db:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS follows(actor TEXT REFERENCES users,creator TEXT REFERENCES users,PRIMARY KEY(actor,creator));
    CREATE TABLE IF NOT EXISTS history(actor TEXT REFERENCES users,video TEXT REFERENCES videos,at REAL,updated REAL,PRIMARY KEY(actor,video));
    """)


@app.get("/api/shelf/{kind}")
def shelf(kind:Literal["following","saved","history"],request:Request):
    joins={"following":"JOIN follows f ON f.creator=v.owner","saved":"JOIN reactions f ON f.video=v.id AND f.kind='save'",
           "history":"JOIN history f ON f.video=v.id"}
    with database() as db:
        user=identity(db,request)
        columns=",".join("v."+col for col in COLS.split(","))
        if kind=="history":
            columns+=",f.at"
        order="f.updated DESC" if kind=="history" else "v.rowid DESC"
        return [dict(r) for r in db.execute(f"SELECT {columns} FROM videos v {joins[kind]} WHERE f.actor=? AND {PUBLIC} ORDER BY {order}",(user["name"],))]


class Preference(BaseModel):
    follow:bool | None=None
    at:float | None=Field(default=None,ge=0,allow_inf_nan=False)


@app.api_route("/api/video/{key}/preference",methods=["GET","POST"])
def preference(key:str,request:Request,data:Preference | None=None):
    with database() as db:
        u=identity(db,request)
        row=video(db,key,u)
        if row["status"]!="approved" or row["visibility"]!="public":
            raise HTTPException(409,"限公開作品")
        who=(u["name"],row["owner"])
        if request.method=="POST":
            if not data:
                raise HTTPException(422,"缺少偏好設定")
            if data.follow is not None and who[0]!=who[1]:
                if data.follow:
                    db.execute("INSERT OR IGNORE INTO follows VALUES(?,?)",who)
                else:
                    db.execute("DELETE FROM follows WHERE actor=? AND creator=?",who)
            if data.at is not None:
                db.execute("INSERT INTO history VALUES(?,?,?,?) ON CONFLICT(actor,video) DO UPDATE SET at=excluded.at,updated=excluded.updated",
                           (who[0],key,min(row["duration"],data.at),time.time()))
        progress=db.execute("SELECT at FROM history WHERE actor=? AND video=?",(who[0],key)).fetchone()
        return {"follow":bool(db.execute("SELECT 1 FROM follows WHERE actor=? AND creator=?",who).fetchone()),"at":progress[0] if progress else 0}
