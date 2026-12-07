#!/usr/bin/env python3
"""Real HTTP regression against a running TinyDrive + AI service, using fresh accounts only.

TINYDRIVE_URL=http://127.0.0.1:9000 python3 tests/workspace_integration.py
"""
import hashlib
import http.client
import json
import os
import secrets
import time
import tempfile
import unittest
from urllib.parse import quote, urlsplit


BASE = urlsplit(os.environ.get("TINYDRIVE_URL", "http://127.0.0.1:9000"))


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tokens = []
        cls.password = "integration-test-password"
        for _ in range(2):
            username = "audit_" + secrets.token_hex(6)
            cls.request("POST", "/api/register", {"username": username, "password": cls.password}, expected=201)
            cls.tokens.append(cls.request("POST", "/api/login", {"username": username, "password": cls.password})[1]["token"])

    @classmethod
    def request(cls, method, path, body=None, token=None, expected=200, headers=None):
        for attempt in range(20):
            head = dict(headers or {})
            if token:
                head["Authorization"] = "Bearer " + token
            data = body
            if isinstance(body, dict):
                data = json.dumps(body).encode()
                head["Content-Type"] = "application/json"
            connection = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=30)
            try:
                connection.request(method, path, body=data, headers=head)
                response = connection.getresponse()
                content = response.read()
                status, result_headers = response.status, dict(response.getheaders())
                if "application/json" in response.getheader("Content-Type", ""):
                    content = json.loads(content)
            finally:
                connection.close()
            if status == 429 and attempt < 19:
                time.sleep(.15)
                continue
            if expected is not None and status != expected:
                raise AssertionError(f"{method} {path}: expected {expected}, got {status}: {str(content)[:400]}")
            return status, content, result_headers

    def api(self, method, path, body=None, expected=200, token=None, **kwargs):
        return self.request(method, path, body, self.tokens[0] if token is None else token, expected, **kwargs)[1]

    def folder(self, parent=0, name=None):
        return self.api("POST", "/api/folders", {"name": name or secrets.token_hex(6), "parent_id": parent}, 201)["id"]

    def upload(self, name=None, parent=0, body=b"meeting notes: ship the project tomorrow\n", expected=201):
        return self.api("POST", f"/api/files?parent_id={parent}&name={quote(name or secrets.token_hex(6)+'.txt')}", body, expected)

    def items(self, parent=0, query=""):
        return self.api("GET", f"/api/items?parent={parent}&q={quote(query)}&sort=size&order=desc")["items"]

    def share(self, node, perm="read", code=None, days=7):
        return self.api("POST", "/api/shares", {"node_id":node, "perm":perm, "code":code, "expire_days":days}, 201)

    def test_directory_search_sort_preview_and_isolation(self):
        folder = self.folder(name="设计_"+secrets.token_hex(3)); parent = int(folder[1:])
        child = self.folder(parent)
        first = self.upload("会议记录.TXT", parent, b"real content")
        second = self.upload("larger.txt", parent, b"x"*100)
        items = self.items(parent)
        self.assertEqual([item["id"] for item in items], [child, "f"+str(second["id"]), "f"+str(first["id"])])
        self.assertEqual(next(f for f in self.api("GET","/api/tree")["folders"] if f["id"]==folder)["count"],3)
        found = self.items(query="会议记录")
        self.assertEqual(len(found),1); self.assertIn("设计_",found[0]["path"])
        self.assertTrue(found[0]["mtime"].endswith("Z"))
        path = f"/api/items/f{first['id']}/content"
        self.assertEqual(self.api("GET",path),b"real content")
        _, content, head = self.request("GET",f"/api/files/{first['id']}",token=self.tokens[0],expected=206,headers={"Range":"bytes=0-3"})
        self.assertEqual(content,b"real"); self.assertEqual(head["Content-Range"],"bytes 0-3/12")
        self.api("GET",path,expected=404,token=self.tokens[1])
        self.api("PATCH",f"/api/items/f{first['id']}",{"name":"stolen"},404,token=self.tokens[1])
        self.api("GET",f"/api/items?parent={parent}",expected=404,token=self.tokens[1])
        self.api("POST","/api/folders",{"parent_id":parent,"name":"stolen"},404,token=self.tokens[1])
        self.api("PATCH",f"/api/items/{folder}",{"parent_id":int(child[1:])},400)
        self.api("PATCH",f"/api/items/f{first['id']}",{"name":"renamed.txt"})
        self.assertEqual(next(item for item in self.items(parent) if item["id"]==f"f{first['id']}")["name"],"renamed.txt")
        self.api("PATCH",f"/api/items/f{first['id']}",{"parent_id":0})
        self.api("PATCH",f"/api/items/f{first['id']}",{"parent_id":0})  # no-op succeeds
        self.folder(parent,name="same")
        self.upload("same",parent,expected=409)
        self.api("GET",f"/api/items/f{first['id']}garbage/content",expected=404)

    def test_trash_batch_restore_conflict_quota_and_purge(self):
        folder = self.folder(); parent=int(folder[1:]); child=self.folder(parent)
        file=self.upload("recover.txt",int(child[1:])); fid=f"f{file['id']}"
        used=self.api("GET","/api/quota")["used"]
        batch=self.api("DELETE",f"/api/items/{folder}")["batch_id"]
        trash=next(b for b in self.api("GET","/api/trash")["batches"] if b["batch_id"]==batch)
        self.assertEqual(trash["item_count"],3);self.assertEqual(trash["days_left"],30)
        self.assertEqual(self.api("GET","/api/quota")["used"],used)
        self.api("GET",f"/api/files/{file['id']}",expected=404)
        self.api("POST",f"/api/trash/{batch}/restore",{},404,token=self.tokens[1])
        self.api("POST",f"/api/trash/{batch}/restore",{})
        self.assertEqual(len(self.items(int(child[1:]))),1)
        batch=self.api("DELETE",f"/api/items/{fid}")["batch_id"]
        duplicate=self.upload("recover.txt",int(child[1:]))
        self.api("POST",f"/api/trash/{batch}/restore",{},409)
        self.api("PATCH",f"/api/items/f{duplicate['id']}",{"name":"another.txt"})
        self.api("POST",f"/api/trash/{batch}/restore",{})
        batch=self.api("DELETE",f"/api/items/{folder}")["batch_id"]
        self.api("DELETE",f"/api/trash/{batch}")
        self.api("DELETE",f"/api/trash/{batch}",expected=404)
        self.assertNotIn(folder,[f["id"] for f in self.api("GET","/api/tree")["folders"]])

    def test_public_share_codes_write_permissions_and_revocation(self):
        folder=self.folder(); parent=int(folder[1:]); file=self.upload("shared.txt",parent)
        unrelated=self.upload()
        read=self.share(folder,code="AB12"); path=read["url"]
        self.request("GET",path)
        self.request("GET",path+"/info",expected=403)
        self.request("GET",path+"/info?code=WRONG",expected=403)
        info=self.request("GET",path+"/info?code=AB12")[1]
        self.assertEqual(info["perm"],"read");self.assertEqual(len(info["files"]),1)
        self.request("GET",path+f"/f{unrelated['id']}?code=AB12",expected=404)
        self.request("PUT",path+f"/f{file['id']}?code=AB12",b"denied",expected=403)
        self.request("POST",path+"/files?code=AB12&name=denied.txt",b"denied",expected=403)
        write=self.share(folder,perm="write",code="CD34",days=None);path=write["url"]
        self.request("PUT",path+f"/f{file['id']}?code=CD34",b"edited on the public page")
        self.assertEqual(self.api("GET",f"/api/files/{file['id']}"),b"edited on the public page")
        new=self.request("POST",path+"/files?code=CD34&name=new.txt",b"new public file",expected=201)[1]
        self.assertIn(new["id"],[item["id"] for item in self.items(parent)])
        self.request("POST",path+"/files?code=CD34&name=new.txt",b"conflict",expected=409)
        self.request("PUT",path+f"/f{unrelated['id']}?code=CD34",b"denied",expected=404)
        direct=self.share(f"f{file['id']}",perm="write",code="EF56")
        self.request("PUT",direct["url"]+f"/f{file['id']}?code=EF56",b"")
        self.assertEqual(self.api("GET",f"/api/files/{file['id']}"),b"")
        self.api("DELETE",f"/api/shares/{write['token']}",expected=404,token=self.tokens[1])
        self.api("DELETE",f"/api/shares/{write['token']}")
        self.request("GET",path+"/info?code=CD34",expected=404)
        status=next(s for s in self.api("GET","/api/shares")["shares"] if s["token"]==write["token"])
        self.assertEqual(status["status"],"canceled");self.assertFalse(status["valid"])
        batch=self.api("DELETE",f"/api/items/{folder}")["batch_id"]
        self.request("GET",read["url"]+"/info?code=AB12",expected=404)
        status=next(s for s in self.api("GET","/api/shares")["shares"] if s["token"]==read["token"])
        self.assertEqual(status["status"],"deleted"); self.assertFalse(status["valid"])
        self.api("POST",f"/api/trash/{batch}/restore",{})
        self.request("GET",read["url"]+"/info?code=AB12")

    def test_chunks_target_dedup_and_limits(self):
        folder=self.folder();parent=int(folder[1:]);name=secrets.token_hex(6)+".txt"
        task=self.api("POST","/api/uploads",{"filename":name,"total_size":6,"total_chunks":2,"parent_id":parent},201)["id"]
        self.api("PUT",f"/api/uploads/{task}/chunks/0",b"abc",201)
        progress=self.api("GET",f"/api/uploads/{task}")
        self.assertEqual(progress["parent_id"],parent);self.assertEqual(progress["chunks"],[0])
        self.api("POST",f"/api/uploads/{task}/complete",{},400)
        self.api("PUT",f"/api/uploads/{task}/chunks/1",b"def",201)
        file=self.api("POST",f"/api/uploads/{task}/complete",{},201)
        self.assertIn(f"f{file['id']}",[item["id"] for item in self.items(parent)])
        self.api("GET",f"/api/uploads/{task}",expected=404)
        instant=self.api("POST","/api/files/check",{"sha256":hashlib.sha256(b"abcdef").hexdigest(),"filename":secrets.token_hex(6)+".txt","size_bytes":6,"parent_id":parent},201)
        self.assertTrue(instant["instant"])
        batch=self.api("DELETE",f"/api/items/f{file['id']}")["batch_id"]
        self.api("DELETE",f"/api/trash/{batch}")
        self.assertEqual(self.api("GET",f"/api/files/{instant['id']}"),b"abcdef")
        self.api("POST","/api/uploads",{"filename":"too-big.bin","total_size":201*1024*1024,"total_chunks":51},413)
        self.api("POST","/api/files/check",{"filename":"too-big.bin","sha256":"a"*64,"size_bytes":201*1024*1024},413)
        self.upload(body=b"")
        oversized = self.upload(body=b"x"*(513*1024))
        self.api("GET", f"/api/items/f{oversized['id']}/content", expected=413)
        unsupported = self.upload("office_"+secrets.token_hex(3)+".docx",body=b"only download")
        for _ in range(50):
            result = self.request("GET", f"/api/items/f{unsupported['id']}/content", token=self.tokens[0], expected=None)
            if result[0] != 202:
                self.assertEqual(result[0], 422)
                break
            time.sleep(.1)
        else:
            self.fail("corrupt Office preview did not finish")

    def test_office_preview_converts_caches_and_isolates_accounts(self):
        from office_fixtures import office_documents
        from io import BytesIO
        from pypdf import PdfReader
        for name, content in office_documents().items():
            with self.subTest(name=name):
                file = self.upload(name, body=content)
                path = f"/api/items/f{file['id']}/content"
                filtered = self.api("GET",f"/api/items?q={quote(name)}&type=doc")["items"]
                self.assertIn(f"f{file['id']}", [item["id"] for item in filtered])
                self.api("GET", path, expected=404, token=self.tokens[1])
                deadline = time.monotonic() + 100
                while time.monotonic() < deadline:
                    status, pdf, headers = self.request("GET", path, token=self.tokens[0], expected=None)
                    if status != 202:
                        self.assertEqual(status, 200, str(pdf))
                        break
                    self.assertIn(pdf["status"], ["queued", "converting"])
                    time.sleep(.3)
                else:
                    self.fail("Office conversion timed out")
                self.assertEqual(headers["Content-Type"], "application/pdf")
                self.assertTrue(pdf.startswith(b"%PDF-"))
                extracted = "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
                self.assertIn("OFFICE_PREVIEW_OK", extracted)
                if name.endswith(("DOCX", "xlsx", "pptx", "odt", "ods", "odp")):
                    self.assertIn("青松", extracted)
                self.assertEqual(self.api("GET",path),pdf)
                _, part, headers = self.request("GET",path,token=self.tokens[0],expected=206,headers={"Range":"bytes=0-4"})
                self.assertEqual(part,b"%PDF-")
                self.assertIn("Content-Range", headers)
                self.assertEqual(self.api("GET",f"/api/files/{file['id']}"),content)
                batch = self.api("DELETE",f"/api/items/f{file['id']}")["batch_id"]
                self.api("GET",path,expected=404)
                self.api("POST",f"/api/trash/{batch}/restore",{})
                self.assertEqual(self.api("GET",path),pdf)

    @unittest.skipUnless(os.environ.get("TINYDRIVE_LARGE_TESTS") == "1", "set TINYDRIVE_LARGE_TESTS=1 for 199 MiB streaming boundary")
    def test_large_stream_and_early_rejection(self):
        time.sleep(.5)
        size = 199 * 1024 * 1024
        with tempfile.TemporaryFile() as body:
            body.truncate(size)
            self.request("POST", "/api/files?name=large_"+secrets.token_hex(4)+".bin", body,
                         self.tokens[0], 201, {"Content-Length":str(size)})
        connection = http.client.HTTPConnection(BASE.hostname, BASE.port or 80, timeout=10)
        try:
            connection.putrequest("POST", "/api/files?name=rejected.bin")
            connection.putheader("Authorization", "Bearer "+self.tokens[0])
            connection.putheader("Content-Length", str(201*1024*1024))
            connection.endheaders()
            response = connection.getresponse()
            self.assertEqual(response.status, 413)
            response.read()
        finally:
            connection.close()

    def test_ai_analysis_tags_and_conversation_persistence(self):
        file=self.upload("analysis_"+secrets.token_hex(4)+".txt",body="项目会议：确定开发计划，下周完成接口测试。\n".encode())
        task=self.api("POST","/api/ai/tasks",{"file_ids":[file["id"]],"type":"summarize"},201)["task_id"]
        for _ in range(80):
            result=self.api("GET",f"/api/ai/tasks/{task}")
            if result["status"] in ("succeeded","failed"):break
            time.sleep(.1)
        self.assertEqual(result["status"],"succeeded",str(result))
        details=self.api("GET",f"/api/files/{file['id']}/ai")
        self.assertTrue(details["results"]); self.assertTrue(details["tags"])
        tag=details["tags"][0]["tag"]
        self.api("POST",f"/api/files/{file['id']}/tags/confirm",{"tags":[tag]})
        self.assertTrue(next(t for t in self.api("GET",f"/api/files/{file['id']}/ai")["tags"] if t["tag"]==tag)["confirmed"])
        cid=self.api("POST","/api/ai/conversations",{})["id"]
        self.api("POST",f"/api/ai/conversations/{cid}/selection",{"file_id":file["id"]})
        self.api("POST",f"/api/ai/conversations/{cid}/model",{"model":"saved-model"})
        for i in range(8):self.api("POST",f"/api/ai/conversations/{cid}/turns",{"question":f"怎么上传{i}","answer":"真实持久化的操作说明","kind":"help"})
        conversation=self.api("GET",f"/api/ai/conversations/{cid}")
        self.assertEqual(conversation["file_id"],file["id"]);self.assertEqual(conversation["model"],"saved-model")
        self.assertEqual(len(conversation["turns"]),8)
        self.api("GET",f"/api/ai/conversations/{cid}",expected=404,token=self.tokens[1])
        self.assertLess(self.api("POST",f"/api/ai/conversations/{cid}/compact",{})["turn_count"],8)
        cleared=self.api("POST",f"/api/ai/conversations/{cid}/clear",{})
        self.assertEqual(cleared["turns"],[]);self.assertEqual(cleared["model"],"saved-model")
        self.api("DELETE",f"/api/ai/conversations/{cid}")
        self.api("GET",f"/api/ai/conversations/{cid}",expected=404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
