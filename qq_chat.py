"""Outgoing QQ official WebSocket connection; one process per bot."""
import asyncio
from collections import OrderedDict, deque
from contextlib import suppress
from dataclasses import replace
from getpass import getpass
import os
import sqlite3
import re
import time
from urllib.parse import quote, urlparse
import aiohttp
from brain import Library, key, reply, track_grounding
from qq_conversation import MemberChat, MemberMemory
from qq_directory import GroupDirectory, NO_ACCESS, NO_TARGET, WIRE, wire_id, parse as directory_command
from qq_picture import download, is_picture
from vision import RecentPictures, FOLLOWUP, VisionError, describe
from qq_teaching import GroupTeaching, command
from yumemi_role import GUEST_ROLE, identity_reply, mixes_speakers

API = "https://api.bot.qq.com"
TOKEN = API + "/app/getAppAccessToken"
INTENTS = 1 << 25
LINK_ERRORS = {"304003", "40054010"}
AUDIT_CODES = {"304023", "304024"}
REPLY_TIMEOUT = 150


def status_line(message):
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def group_text(content, bot_ids):
    text = content.strip() if isinstance(content, str) else ""
    mention = WIRE.match(text)
    if mention and wire_id(mention) in bot_ids:
        text = text[mention.end():]
    return re.sub(r"^@星野梦美(?:\s+|$)", "", text).strip()

class ApiError(Exception):
    def __init__(self, status, code, link_denied=False):
        self.status = status
        self.code = str(code) if re.fullmatch(r"\d{1,12}", str(code)) else ""
        self.link_denied = self.code in LINK_ERRORS or link_denied
        super().__init__(f"HTTP {status}，QQ 错误码 {self.code or '未提供'}")

class QQ:
    def __init__(self, session, library, appid, secret, sandbox=False):
        self.http, self.lib, self.appid, self.secret = session, library, appid, secret
        self.base = "https://sandbox.api.sgroup.qq.com" if sandbox else API
        self.token, self.expiry = "", 0
        self.token_lock = asyncio.Lock()
        self.session_id, self.seq = "", None
        self.chats, self.seen = OrderedDict(), OrderedDict()
        self.bot_ids = {str(appid)}
        self.pending = {}
        self.ready = asyncio.Queue()
        self.capacity = asyncio.Semaphore(256)
        self.teaching = GroupTeaching(library, appid)
        self.memory = MemberMemory(library, appid)
        self.directory = GroupDirectory(self)
        self.member_api_denied_until = 0
        self.pictures = RecentPictures()
        self.question_ids = OrderedDict()

    def correction_anchor(self, d, who, state):
        ref = d.get("message_reference") or {}
        if isinstance(ref, dict) and ref.get("message_id"):
            saved = self.question_ids.get((*who, ref["message_id"]))
            return saved[1:] if saved and time.monotonic()-saved[0] < 1800 else ("",False,False)
        return (state.last_question,state.last_shared,state.last_global) if time.monotonic()-state.last_question_time < 1800 else ("",False,False)

    async def json(self, method, url, **kwargs):
        async with self.http.request(method, url, allow_redirects=False, **kwargs) as res:
            try:
                data = await res.json(content_type=None)
            except (UnicodeError, ValueError):
                data = None
            valid = isinstance(data, dict)
            code = (data.get("err_code") or data.get("code")) if valid else None
            if not (200 <= res.status < 300 and valid and code in (None, "", 0, "0")):
                message = str(data.get("message") or data.get("msg") or "") if valid else ""
                denied = bool(re.search(r"url_not_allowed|不允许(?:包含|发送)\s*(?:url|链接)|(?:url|域名).{0,10}(?:未报备|未备案|不在白名单)", message, re.I))
                raise ApiError(res.status, code, denied)
            return data

    async def auth(self):
        async with self.token_lock:
            if time.monotonic()>=self.expiry:
                data=await self.json("POST",TOKEN,json={"appId":self.appid,"clientSecret":self.secret})
                self.token=data["access_token"]
                self.expiry=time.monotonic()+max(1,int(data["expires_in"])-60)
            return "QQBot "+self.token

    async def api(self, method, path, **kwargs):
        for attempt in range(2):
            headers={"Authorization":await self.auth(),"X-Union-Appid":self.appid}
            try:
                return await self.json(method,self.base+path,headers=headers,**kwargs)
            except ApiError as exc:
                if exc.status!=401 or attempt: raise
                self.expiry=0

    async def verified_mentions(self, group, content, rows):
        """Confirm a lone alternate identifier through QQ before using it as a group account."""
        if len(rows)>1 or any(not isinstance(row,dict) or row.get("member_openid") or row.get("scope")=="all" for row in rows):
            return rows
        marks = {wire_id(m) for m in WIRE.finditer(content)} - self.bot_ids
        candidate = rows[0].get("id") if rows else next(iter(marks),None)
        if (not isinstance(candidate,str) or (rows and candidate in marks) or not re.fullmatch(r"[0-9A-Za-z_-]{24,128}",candidate)
                or marks-{candidate} or candidate in self.bot_ids or time.monotonic()<self.member_api_denied_until):
            return rows
        try:
            record = await self.api("GET","/v2/groups/"+quote(group,safe="")+"/members/"+quote(candidate,safe=""))
        except ApiError as exc:
            if exc.code=="11253":
                self.member_api_denied_until = time.monotonic()+300
            return rows
        except (OSError,asyncio.TimeoutError,aiohttp.ClientError):
            return rows
        if not isinstance(record,dict) or record.get("member_openid")!=candidate or record.get("bot"):
            return rows
        return [{**record, **(rows[0] if rows else {}), "member_openid":candidate}]

    async def receive(self, d):
        group, mid = d.get("group_openid"),d.get("id")
        author=d.get("author") or {}
        user=author.get("member_openid") or author.get("id")
        if not group or not mid or not user or author.get("bot") or (group,mid) in self.seen: return
        who=(group,user)
        state=replace(self.chats.get(who,MemberChat()))
        label = author.get("member_nickname") or author.get("username")
        state.sender_display = label.strip()[:96] if isinstance(label,str) else ""
        state.correction_target,state.correction_shared,global_target = d["_anchor"] if "_anchor" in d else self.correction_anchor(d, who, state)
        previous_question_time = state.last_question_time
        content = group_text(d.get("content"), self.bot_ids)
        legacy = command(content)
        if legacy and legacy[0]=="这样回" and state.correction_target and not global_target:
            legacy = None
        if d.get("message_reference") and re.match(r"(?:不对|应该|这样回|改成|你应该|我希望你这样)",content):
            state.lesson_step = ""
        if legacy and (legacy[0] == "教学帮助" or legacy[0] == "教你" and not re.search(r"=>|＝＞|→", legacy[1])):
            legacy = None
        teaching = False
        visual = False
        started = time.monotonic()
        try:
            answer = None
            attachments = d.get("attachments") or []
            raw_rows = d.get("mentions") or []
            rows = [r for r in raw_rows if not isinstance(r,dict) or not (r.get("is_you") or r.get("id") in self.bot_ids or r.get("member_openid") in self.bot_ids)] if isinstance(raw_rows,list) else [None]
            intro = directory_command(content,rows)
            if attachments and intro and intro.mode in {"query","name_try"} and not rows and not WIRE.search(content) and not re.search("[@＠]",content):
                intro = None
            if intro and intro.mode=="name_try":
                if not identity_reply(key(content)):
                    answer = await asyncio.to_thread(self.directory.name_lookup,group,user,intro.label)
                if answer is None:
                    intro = None
            if intro:
                teaching = True
                state.lesson_step, state.last_question, state.last_question_time = "", "", 0
                state.pending, state.pending_record = 0, ()
                try:
                    if answer is None:
                        if intro.mode in {"query","add","unverified"}:
                            rows = await self.verified_mentions(group,content,rows)
                            intro = directory_command(content,rows) or intro
                        answer = await self.directory.handle(intro,{**d,"mentions":rows},group,user,mid)
                        if answer==NO_TARGET:
                            status_line(f"群友未绑定，QQ 提及记录 {len(rows)} 条，正文账号标记 {len(list(WIRE.finditer(content)))} 个。")
                except ApiError as exc:
                    status_line(f"读取群名单失败：{exc}")
                    answer = NO_ACCESS if exc.code=="11253" else "QQ 暂时没有返回群名单。可以用“认识这些群友”分批点选。"
                except (aiohttp.ClientError, OSError):
                    answer = "这次取群名单时网络中断了。稍后重试，或者分批 @ 群友介绍给我。"
                except sqlite3.Error as exc:
                    status_line("群友记录读写失败：" + type(exc).__name__)
                    answer = "这次没能读取群友记录，请稍后再问一次。" if intro.mode=="query" else "这次没能确认介绍已保存，请稍后再发一次。"
            elif attachments or FOLLOWUP.search(content) and not legacy and not state.lesson_step and not re.match(r"(?:以后|如果|教你|不对)",content):
                visual = True
                pictures = [a for a in attachments if is_picture(a)]
                if attachments:
                    self.pictures.items.pop(who,None)
                if attachments and len(pictures) != 1:
                    raise VisionError("请一次发一张图片，并在同一条消息里 @我。")
                picture = await download(self,pictures[0]) if pictures else self.pictures.get(who)
                if picture is None:
                    raise VisionError("请把想问的那张图和 @ 放在同一条消息里发给我。")
                answer = await asyncio.to_thread(describe,picture,content)
                self.pictures.put(who,picture)
                state.topic, state.source, state.lesson_step = "vision", "", ""
                state.pending, state.pending_record, state.ask_city = 0, (), False
                state.history=(*state.history[-3:], (content or "请看这张图片", answer[:850]))
            if legacy and answer is None:
                try:
                    answer = await asyncio.to_thread(self.teaching.handle, legacy, group, user, mid, state.correction_target)
                except ValueError as exc:
                    answer = str(exc)
                teaching = answer is not None
                if teaching and legacy[0]=="教你" and answer.startswith(("记住啦","已改好")):
                    state.last_question = re.split(r"[｜|]|=>|＝＞|→",legacy[1],maxsplit=1)[0].strip()
                    state.last_question_time, state.last_shared, state.last_global = time.monotonic(), False, True
            if answer is None and content:
                answer, teaching = await asyncio.to_thread(self.memory.respond, group, user, mid, content, state)
                if answer is None:
                    answer = await asyncio.wait_for(asyncio.to_thread(reply, self.lib, state, content), REPLY_TIMEOUT)
                    state.last_global = bool(state.matched_key)
                    if state.nickname and answer == "嗨，我在。" and key(content) in {"你好", "您好", "嗨", "哈喽", "hello"}:
                        answer = f"嗨，{state.nickname}！"
                elif not teaching:
                    state.topic, state.source, state.pending, state.ask_city = "chat", "", 0, False
                    state.history = (*state.history[-3:], (content[:650], answer[:850]))
                    track_grounding(state,content)
                if not teaching:
                    answer = await asyncio.to_thread(self.memory.current_answer,group,user,content,answer,state)
                    if mixes_speakers(answer,state.nickname):
                        answer = GUEST_ROLE
                        state.history = (*state.history[:-1], (content[:650],answer))
            if answer is None:
                if not content and state.last==NO_TARGET:
                    answer = "这次只收到了给我的提醒。直接打字发“记住群友 小铭同学 叫铭远，是我的朋友”就行。"
                else:
                    answer = "我目前能读文字。你想问图片或文件里的哪一部分？" if d.get("attachments") else "我在呀。"
        except VisionError as exc:
            answer = str(exc)
        except Exception as exc:
            # A timed-out thread may still own the working copy of the conversation.
            state = replace(self.chats.get(who, MemberChat()))
            if visual:
                status_line("图片处理失败：" + type(exc).__name__)
                answer = "这次没能读到图片，请重新发图并 @我。"
            elif isinstance(exc, asyncio.TimeoutError):
                status_line("回答用时过长，准备发送超时提示。")
                answer = "刚才等得有点久。你可以稍后再问我一次。"
            else:
                status_line("生成回答失败：" + type(exc).__name__)
                answer = "这句我暂时没答上来，可以换个说法吗？"
        if content and not teaching and not visual:
            state.last_question = content[:500]
            state.last_question_time = time.monotonic()
        state.correction_target = None
        state.turn_snapshot = None
        if not teaching and state.topic == "web" and state.source:
            answer = answer.partition("\n来源：")[0].strip()
        answer = answer or "这句我没听清，可以再说一次吗？"
        path="/v2/groups/"+quote(group,safe="")+"/messages"
        body={"content":answer,"msg_type":0,"msg_id":mid,"msg_seq":1}
        try:
            outgoing = await self.send_reply(path, body)
        except ApiError as exc:
            if not exc.link_denied:
                raise
            status_line(f"QQ 拒绝了含网址的消息（{exc}），准备发送文字提示。")
            answer = "QQ 没允许发这条网址。你可以在桌面版查同一问题，再问我“来源”。"
            outgoing = await self.send_reply(path, {**body, "content": answer})
        if visual:
            state.last_question, state.last_question_time = "", 0
        if state.last_question and state.last_question_time != previous_question_time and not visual:
            for message_id in (mid,outgoing):
                if isinstance(message_id,str) and message_id:
                    self.question_ids[(*who,message_id)] = (state.last_question_time,state.last_question,state.last_shared,state.last_global)
            while len(self.question_ids)>8192:
                self.question_ids.popitem(last=False)
        state.last = answer
        self.chats[who]=state;self.chats.move_to_end(who)
        self.seen[group,mid]=True
        if len(self.chats)>1024: self.chats.popitem(last=False)
        if len(self.seen)>4096: self.seen.popitem(last=False)
        status_line(f"本条群消息处理完成，用时 {time.monotonic()-started:.1f} 秒。")

    async def send_reply(self, path, body):
        for attempt in range(3):
            try:
                result = await self.api("POST", path, json=body)
                audit = (result.get("data") or {}) if isinstance(result, dict) else {}
                if isinstance(audit, dict) and audit.get("message_audit"):
                    status_line("QQ 已接收，正在审核。")
                else:
                    status_line("QQ 接口已接收回复。")
                return result.get("id") if isinstance(result,dict) else None
            except ApiError as exc:
                if exc.code in AUDIT_CODES:
                    status_line(f"QQ 已接收，正在审核（{exc}）。")
                    return
                if exc.link_denied or exc.status not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise
            except (aiohttp.ClientError, asyncio.TimeoutError):
                if attempt == 2:
                    raise
            # Retain the same msg_id and msg_seq so QQ can deduplicate a retry.
            await asyncio.sleep(2**attempt)

    async def enqueue(self, data):
        author = data.get("author") or {}
        who = (data.get("group_openid"), author.get("member_openid") or author.get("id"))
        if author.get("bot"):
            return
        if not all(who) or not data.get("id"):
            status_line("收到群 @，但事件缺少回复所需的标识。")
            return
        status_line("收到群 @。")
        data = dict(data, _anchor=self.correction_anchor(data,who,self.chats.get(who,MemberChat())))
        await self.capacity.acquire()
        if who not in self.pending:
            self.pending[who] = deque()
            self.ready.put_nowait(who)
        self.pending[who].append(data)

    async def worker(self):
        while True:
            who = await self.ready.get()
            messages = self.pending[who]
            try:
                await self.receive(messages.popleft())
            except Exception as exc:
                status_line("本条回复失败：" + (str(exc) if isinstance(exc, ApiError) else type(exc).__name__))
            finally:
                self.capacity.release()
                if messages:
                    self.ready.put_nowait(who)
                else:
                    del self.pending[who]
                self.ready.task_done()

    async def connect(self):
        endpoint=(await self.api("GET","/gateway"))["url"]
        parsed=urlparse(endpoint)
        if parsed.scheme!="wss" or not (parsed.hostname or "").endswith(".qq.com"):
            raise ValueError("网关地址异常")
        async with self.http.ws_connect(endpoint,timeout=aiohttp.ClientWSTimeout(ws_close=5)) as ws:
            hello=await ws.receive_json(timeout=20)
            if hello.get("op")!=10: raise ValueError("未收到网关握手")
            interval=float(hello["d"]["heartbeat_interval"])/1000
            token=await self.auth()
            if self.session_id and self.seq is not None:
                login={"op":6,"d":{"token":token,"session_id":self.session_id,"seq":self.seq}}
            else:
                login={"op":2,"d":{"token":token,"intents":INTENTS,"shard":[0,1],"properties":{"$os":os.name,"$browser":"xiaozhi","$device":"desktop"}}}
            await ws.send_json(login)
            ack=asyncio.Event();ack.set()
            async def heartbeat():
                while True:
                    await asyncio.sleep(interval)
                    if not ack.is_set():
                        await ws.close();return
                    ack.clear()
                    await ws.send_json({"op":1,"d":self.seq})
            task=asyncio.create_task(heartbeat())
            try:
                async for packet in ws:
                    if packet.type!=aiohttp.WSMsgType.TEXT: break
                    e=packet.json();op=e["op"]
                    if op==0:
                        if e.get("t")=="READY":
                            self.session_id=e["d"]["session_id"]
                            self_id = (e["d"].get("user") or {}).get("id")
                            if self_id:
                                self.bot_ids.add(str(self_id))
                            print("已连接 QQ，可以在测试群 @机器人 说“你好”。",flush=True)
                        elif e.get("t")=="GROUP_AT_MESSAGE_CREATE":
                            await self.enqueue(e["d"])
                        self.seq=e.get("s",self.seq)
                    elif op==11: ack.set()
                    elif op==1: await ws.send_json({"op":1,"d":self.seq})
                    elif op==7: break
                    elif op==9:
                        self.session_id,self.seq,self.expiry="",None,0
                        print("登录会话失效，请核对 AppID、密钥和群消息订阅权限。",flush=True);break
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError): await task

    async def serve(self):
        workers = [asyncio.create_task(self.worker()) for _ in range(4)]
        wait=2
        try:
            while True:
                start=time.monotonic()
                try:
                    await self.connect()
                except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ApiError, KeyError, ValueError) as exc:
                    print("连接失败。",str(exc) if isinstance(exc,ApiError) else type(exc).__name__,flush=True)
                if time.monotonic()-start>60: wait=2
                print(f"{wait} 秒后重连；按 Ctrl+C 退出。",flush=True)
                await asyncio.sleep(wait);wait=min(60,wait*2)
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)

async def main():
    print("星野梦美 QQ 群连接器 · Qwen3.5-9B 版 2026.12.11.4",flush=True)
    appid=os.getenv("QQ_BOT_APPID") or input("输入 QQ 开放平台的 AppID：").strip()
    secret=os.getenv("QQ_BOT_SECRET") or getpass("输入 AppSecret（输入时不显示）：").strip()
    if not appid or not secret: raise SystemExit("AppID 和 AppSecret 都需要填写。")
    mode=os.getenv("QQ_BOT_MODE") or input("常规连接直接按回车；后台明确使用旧版沙箱时输入 sandbox：").strip() or "normal"
    if mode not in {"normal","sandbox"}: raise SystemExit("模式应为 normal 或 sandbox。")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        bot = QQ(session, Library(), appid, secret, mode=="sandbox")
        print(bot.teaching.instructions(), flush=True)
        await bot.serve()

if __name__=="__main__":
    try: asyncio.run(main())
    except KeyboardInterrupt: pass
