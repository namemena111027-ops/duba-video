import os
import tempfile
import subprocess
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

tmp=tempfile.TemporaryDirectory()
os.environ["DUBA_DATA"]=tmp.name
from fastapi.testclient import TestClient
import app

class ForestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.movie=Path(tmp.name)/"fixture.webm"
        subprocess.run(["ffmpeg","-loglevel","error","-f","lavfi","-i","testsrc2=size=160x90:rate=12","-t","3","-c:v","libvpx",str(cls.movie)],check=True)
        cls.users={}
        for name,role in [("author","creator"),("viewer","creator"),("review","reviewer"),("other","senior")]:
            client=TestClient(app.app,headers={"X-Duba":"1"})
            assert client.post("/api/account/register",json={"name":name,"password":"test-fixture-only"}).status_code==200
            with app.database() as db: db.execute("UPDATE users SET role=? WHERE name=?",(role,name))
            cls.users[name]=client
        cls.guest=TestClient(app.app)

    def upload(self,visibility="public"):
        r=self.users["author"].post("/api/upload",params={"title":"森林觀察","visibility":visibility},content=self.movie.read_bytes())
        self.assertEqual(r.status_code,200,r.text)
        return r.json()["id"]

    def act(self,user,key,action,rev,reason="測試紀錄"):
        return self.users[user].post(f"/api/video/{key}/action",json=dict(action=action,rev=rev,reason=reason))

    def test_review_report_appeal(self):
        key=self.upload()
        media="/media/"+key
        self.assertEqual(self.guest.get(media).status_code,404)
        self.assertNotIn(key,self.guest.get("/api/catalog/public").text)
        self.assertEqual(self.users["review"].get(media,headers={"Range":"bytes=0-31"}).status_code,206)
        self.assertEqual(self.act("author",key,"approved",1).status_code,403)
        self.assertEqual(self.act("review",key,"approved",1).status_code,200)
        self.assertEqual(self.guest.get(media).content,self.movie.read_bytes())
        self.assertIn(key,self.users["author"].get("/api/inbox").text)
        for _ in range(2):self.assertEqual(self.act("viewer",key,"report",2).status_code,200)
        self.assertEqual(sum(t["video"]==key for t in self.users["review"].get("/api/tickets").json()),1)
        self.assertEqual(self.guest.get(media).status_code,200)
        self.assertEqual(self.act("review",key,"removed",2).status_code,200)
        self.assertEqual(self.guest.get(media).status_code,404)
        self.assertEqual(self.act("author",key,"appeal",3).status_code,200)
        self.assertEqual(self.act("review",key,"restore",3).status_code,403)
        self.assertEqual(self.act("other",key,"restore",3).status_code,200)
        self.assertEqual(self.guest.get(media).status_code,200)

    def test_changes_private_rejection(self):
        key=self.upload("private")
        for user,action,rev in [("review","changes",1),("author","resubmit",2),("review","approved",3)]:
            self.assertEqual(self.act(user,key,action,rev).status_code,200)
        self.assertEqual(self.guest.get("/media/"+key).status_code,404)
        key=self.upload()
        self.assertEqual(self.act("review",key,"rejected",1).status_code,200)
        self.assertEqual(self.guest.get("/api/video/"+key).status_code,404)

    def test_racing_decisions(self):
        for _ in range(10):
            key=self.upload()
            with ThreadPoolExecutor(2) as pool:
                results=list(pool.map(lambda user:self.act(user,key,"approved",1).status_code,["review","other"]))
            self.assertEqual(sorted(results),[200,409])

    def test_personal_shelves_and_media_visibility(self):
        key = self.upload()
        self.act("review", key, "approved", 1)
        viewer = self.users["viewer"]
        prefix = f"/api/video/{key}"
        self.assertEqual(viewer.post(prefix + "/preference", json={"follow": True, "at": 1.5}).json(), {"follow": True, "at": 1.5})
        viewer.post(prefix + "/social", json={"kind": "save"})
        def lookup(actor, shelf):
            return {row["id"]: row for row in actor.get("/api/shelf/" + shelf).json()}
        for kind in ["following", "history", "saved"]:
            self.assertIn(key, lookup(viewer, kind))
            self.assertNotIn(key, lookup(self.users["other"], kind))
        self.assertEqual(lookup(viewer, "history")[key]["at"], 1.5)
        self.act("viewer", key, "report", 2)
        self.act("review", key, "removed", 2)
        for kind in ["following", "history", "saved"]:
            self.assertNotIn(key, lookup(viewer, kind))

    def test_invalid_upload(self):
        r=self.users["author"].post("/api/upload?title=test",content=b"not a video")
        self.assertEqual(r.status_code,422)

    def test_interactions(self):
        key=self.upload()
        self.act("review",key,"approved",1)
        viewer=self.users["viewer"]
        notes=f"/api/video/{key}/notes"
        self.assertEqual(viewer.post(notes,json={"text":"露水","at":1}).status_code,403)
        self.assertEqual(viewer.post("/api/quiz",json=[0,1,0,1,0]).status_code,200)
        self.assertEqual(viewer.post(notes,json={"text":"露水","at":1}).status_code,200)
        self.assertEqual(self.guest.get("/api/video/"+key).json()["notes"],[{"text":"露水","at":1.0}])
        social=f"/api/video/{key}/social"
        for _ in range(2):
            self.assertEqual(viewer.post(social,json={"kind":"gift","request_id":"same"}).status_code,200)
        self.assertEqual(viewer.get("/api/me").json()["apples"],99)
        self.assertEqual(self.users["author"].get("/api/me").json()["apples"],101)
        viewer.post(social,json={"kind":"save"})
        self.assertIn("save",viewer.get(social).json()["mine"])
        viewer.post(social,json={"kind":"comment","text":"第一則留言"})
        self.assertEqual(self.guest.get(social).json()["comments"][0]["body"],"第一則留言")

if __name__=="__main__":
    unittest.main()
