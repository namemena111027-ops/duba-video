"""Run the real server and isolate all generated accounts/media in a temporary directory."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

def run():
    with tempfile.TemporaryDirectory() as directory, sync_playwright() as pw:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        url=f"http://127.0.0.1:{port}"
        env={**os.environ,"DUBA_DATA":directory}
        server=subprocess.Popen([sys.executable,"-m","uvicorn","app:app","--port",str(port),"--log-level","error"],env=env)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(url,timeout=1).close()
                    break
                except OSError:
                    time.sleep(.05)
            movie=Path(directory)/"forest.webm"
            subprocess.run(["ffmpeg","-loglevel","error","-f","lavfi","-i","testsrc2=size=320x180:rate=24","-t","5","-c:v","libvpx",str(movie)],check=True)
            engine=os.environ.get("BROWSER_ENGINE","chromium")
            options={"executable_path":os.environ.get("CHROME_BIN")} if engine=="chromium" else {}
            browser=getattr(pw,engine).launch(**options)
            print(engine,browser.version,flush=True)
            errors=[]
            author=browser.new_page()
            reviewer=browser.new_page()
            viewer=browser.new_page()
            senior=browser.new_page()
            evidence=Path("test-results");evidence.mkdir(exist_ok=True)
            for page,name in [(author,"作者甲"),(reviewer,"審核員"),(viewer,"觀眾乙"),(senior,"複審員")]:
                page.on("pageerror",lambda e:errors.append(str(e)))
                page.goto(url+"/#account")
                page.get_by_label("帳號",exact=True).fill(name)
                page.get_by_label("密碼",exact=False).fill("fixture-password")
                page.get_by_role("button",name="註冊").click()
                expect(page).to_have_url(url+"/#studio")
            subprocess.run([sys.executable,"app.py","審核員","reviewer"],env=env,check=True)
            subprocess.run([sys.executable,"app.py","複審員","senior"],env=env,check=True)
            author.locator("input[type=file]").set_input_files(movie)
            author.get_by_label("作品標題").fill("蕨葉觀察")
            author.get_by_role("button",name="提交人工審核").click()
            expect(author.get_by_role("link",name="蕨葉觀察")).to_be_visible()
            viewer.goto(url)
            expect(viewer.get_by_role("link",name="蕨葉觀察")).to_have_count(0)
            reviewer.goto(url+"/#review")
            reviewer.get_by_role("link",name="蕨葉觀察").click()
            reviewer.wait_for_function("document.querySelector('video').readyState >= 1")
            reviewer.get_by_role("button",name="播放",exact=True).click()
            reviewer.wait_for_function("document.querySelector('video').currentTime > 0.2")
            reviewer.go_back()
            reviewer.get_by_label("理由或證據時間點").fill("已觀看測試片段")
            reviewer.get_by_role("button",name="審核通過").click()
            expect(reviewer.get_by_role("status")).to_have_text("案件已記錄。")
            viewer.goto(url)
            viewer.get_by_role("searchbox").fill("蕨")
            viewer.get_by_role("link",name="蕨葉觀察").click()
            viewer.get_by_role("button",name="播放",exact=True).click()
            viewer.wait_for_function("document.querySelector('video').currentTime > 0.2")
            viewer.get_by_role("button",name="暫停",exact=True).click()
            viewer.locator("#seek").focus()
            viewer.keyboard.press("End")
            viewer.wait_for_function("document.querySelector('video').currentTime > 4.9")
            viewer.keyboard.press("Home")
            viewer.wait_for_function("document.querySelector('video').currentTime < 0.1")
            viewer.get_by_label("彈幕文字").fill("在葉子下面")
            viewer.get_by_role("button",name="送出",exact=True).click()
            for i,a in enumerate([0,1,0,1,0]):
                viewer.locator(f'input[name=q{i}][value="{a}"]').check()
            viewer.get_by_role("button",name="確認答案").click()
            expect(viewer.locator("#quiz")).to_be_hidden()
            viewer.get_by_role("button",name="送出",exact=True).click()
            expect(viewer.get_by_role("status")).to_have_text("彈幕已發布。")
            viewer.reload()
            viewer.get_by_text("彈幕紀錄",exact=True).click()
            expect(viewer.locator("#list")).to_contain_text("在葉子下面")
            viewer.get_by_role("button",name="收藏",exact=True).click()
            expect(viewer.get_by_role("button",name="收藏",exact=True)).to_have_attribute("aria-pressed","true")
            viewer.get_by_role("button",name="關注創作者").click()
            expect(viewer.get_by_role("button",name="關注創作者")).to_have_attribute("aria-pressed","true")
            viewer.get_by_role("button",name="投餵一顆蘋果").click()
            expect(viewer.get_by_role("status")).to_have_text("已從背包投餵一顆蘋果。")
            viewer.emulate_media(reduced_motion="reduce")
            for width in [320,375,390,430,768,1024,1280,1440,1920]:
                viewer.set_viewport_size({"width":width,"height":840})
                assert viewer.evaluate("document.documentElement.scrollWidth<=innerWidth"), ("overflow",width)
            for width in [390,1280]:
                viewer.set_viewport_size({"width":width,"height":840})
                viewer.screenshot(path=str(evidence/f"player-{width}.png"))
            viewer.goto(url + "/#following")
            expect(viewer.locator("#followingList").get_by_role("link", name="蕨葉觀察")).to_be_visible()
            viewer.get_by_role("link", name="我的", exact=True).click()
            expect(viewer.locator("#savedList").get_by_role("link", name="蕨葉觀察")).to_be_visible()
            expect(viewer.locator("#historyList").get_by_role("link", name="蕨葉觀察")).to_be_visible()
            viewer.goto(url)
            viewer.get_by_label("理由或證據時間點").fill("測試重新審查")
            viewer.get_by_role("button",name="檢舉",exact=True).click()
            expect(viewer.get_by_role("status")).to_have_text("案件已記錄。")
            reviewer.reload()
            reviewer.get_by_label("理由或證據時間點").fill("測試下架")
            reviewer.once("dialog",lambda dialog:dialog.accept())
            reviewer.get_by_role("button",name="下架",exact=True).click()
            expect(reviewer.get_by_role("status")).to_have_text("案件已記錄。")
            viewer.reload()
            expect(viewer.get_by_text("目前還沒有公開投稿。",exact=False)).to_be_visible()
            author.reload()
            author.get_by_label("理由或證據時間點").fill("提供補充說明")
            author.get_by_role("button",name="申訴",exact=True).click()
            expect(author.get_by_role("status")).to_have_text("案件已記錄。")
            senior.goto(url+"/#review")
            senior.get_by_label("理由或證據時間點").fill("新證據支持恢復")
            senior.get_by_role("button",name="撤銷處置").click()
            expect(senior.get_by_role("status")).to_have_text("案件已記錄。")
            viewer.reload()
            expect(viewer.get_by_role("link",name="蕨葉觀察")).to_be_visible()
            assert not errors,errors
            print("PASS browser signup, upload, private preview, decision, search, playback, pause, seek, quiz, persisted danmaku, collection, nine widths")
            browser.close()
        finally:
            server.terminate()
            server.wait()

if __name__=="__main__":
    run()
