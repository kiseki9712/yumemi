"""Shared, offline dialogue and editable question/answer library."""
import difflib
import os
import random
import sqlite3
import sys
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from almanac import clock, forecast, WEATHER
from dialogue import discuss
from yumemi_role import GUEST_ROLE, confirm_visitor_name, identity_reply, mixes_speakers
from web_lookup import intent, lookup

BASE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
GREETING = "欢迎来到星象馆，这里有美丽的、无穷的光辉，满天的星星正等着大家的到来"
DEFAULT_DB = BASE / "星野梦美知识库.sqlite3"
LEGACY_DB = BASE / "小枝知识库.sqlite3"
if not DEFAULT_DB.exists() and LEGACY_DB.exists():
    DEFAULT_DB = LEGACY_DB
EXAMPLES = [
    (["你好", "您好", "嗨", "哈喽", "hello"], GREETING),
    (["你是谁", "你叫什么名字"], "我叫星野梦美。"),
    (["谢谢", "多谢", "感谢"], "不用谢！下次遇到有意思的问题，也带来聊聊吧。"),
    (["晚安", "我要睡了"], "晚安，祝你今晚睡个好觉。"),
    (["早上好", "早安"], "早上好！今天打算先做哪件事？"),
    (["今天有点累", "我累了", "好累啊"], "辛苦了。是今天事情太多，还是有件事特别费心？"),
    (["事情太多", "作业太多了"], "挑一件十分钟内能做完的小事怎么样？做完它，就少一件挂在心上的事。"),
    (["离合器有什么用", "离合器的作用是什么"], "离合器可以接合或切断发动机与传动系统之间的动力，方便汽车平稳起步和换挡。"),
]

def key(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if c.isalnum())

TOPICS = ["如果明天多出一个小时，你最想拿来做什么？", "你最近学过的东西里，哪一样最想亲手试试？", "如果能给自行车加一种功能，你会怎么设计？"]
COMMANDS = {"帮助", "现在几点", "几点了", "找个话题", "换个话题", "再说一次", "是", "不是"}
ONLINE_QUESTIONS = {"你能联网吗","能联网吗","你可以联网吗","你会联网吗","你能上网吗","怎么联网","怎么让你联网"}

class Library:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("XIAOZHI_DB") or DEFAULT_DB)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS entries(id INTEGER PRIMARY KEY, answer TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS phrases(k TEXT PRIMARY KEY, text TEXT NOT NULL, entry INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE)")
            db.execute("CREATE TABLE IF NOT EXISTS kb_version (slot INTEGER PRIMARY KEY, rev INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO kb_version VALUES(1,0)")
            for table in ("entries", "phrases"):
                for event in ("INSERT", "UPDATE", "DELETE"):
                    db.execute(f"""CREATE TRIGGER IF NOT EXISTS rev_{table}_{event} AFTER {event} ON {table}
                               BEGIN UPDATE kb_version SET rev=rev+1 WHERE slot=1; END""")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for phrases, answer in EXAMPLES:
                    self._write(db, None, phrases, answer)
            elif version == 1:
                for question, old, new in [
                    ("你好","你好呀，我是小枝。今天想聊点什么？也可以让我“找个话题”。",GREETING),
                    ("你是谁","我叫小枝，是个可以跟着你学问答的小机器人。","我叫星野梦美。")
                ]:
                    db.execute("UPDATE entries SET answer=? WHERE answer=? AND id IN (SELECT entry FROM phrases WHERE k=?)",(new,old,key(question)))
            if version < 2:
                db.execute("PRAGMA user_version=2")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _write(self, db, entry, phrases, answer):
        answer = answer.strip()
        if not answer or len(answer)>1000:
            raise ValueError("回答请写 1～1000 个字符。")
        normalized = {}
        for phrase in phrases:
            phrase = phrase.strip()
            if not phrase:
                continue
            k = key(phrase)
            if confirm_visitor_name(phrase):
                raise ValueError("群友的称呼要按当前账号核对，不能设成所有人共用的固定答案。")
            if identity_reply(k) and answer != identity_reply(k):
                raise ValueError("星野梦美会保留自己的名字和身份，请换一句日常问法。")
            if not k or len(phrase)>120 or k in COMMANDS:
                raise ValueError("问法须含文字或数字，最多 120 个字符；帮助、是、几点了等是内置指令。")
            normalized.setdefault(k, phrase)
        if not normalized:
            raise ValueError("请至少写一种问法。")
        if entry is None:
            entry = db.execute("INSERT INTO entries(answer) VALUES(?)", (answer,)).lastrowid
        else:
            if not db.execute("UPDATE entries SET answer=? WHERE id=?", (answer, entry)).rowcount:
                raise ValueError("这条问答已被移除，请重新选择。")
            db.execute("DELETE FROM phrases WHERE entry=?", (entry,))
        for k, phrase in normalized.items():
            if db.execute("SELECT 1 FROM phrases WHERE k=?", (k,)).fetchone():
                raise ValueError("“"+phrase+"”已经属于另一条问答，请在原条目中修改。")
            db.execute("INSERT INTO phrases VALUES(?,?,?)", (k, phrase, entry))
        return entry

    def _check_editor(self, db, entry, expected):
        if expected is not None:
            rows = db.execute("""SELECT p.text,e.answer FROM entries e JOIN phrases p ON p.entry=e.id
                                 WHERE e.id=? ORDER BY p.rowid""",(entry,)).fetchall()
            if not rows or ([r[0] for r in rows], rows[0][1]) != expected:
                raise ValueError("这条问答在编辑期间已变更。请重新选中它，核对最新内容再保存。")

    def save(self, entry, phrases, answer, expected=None):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._check_editor(db, entry, expected)
            return self._write(db, entry, phrases, answer)

    def teach_aliases(self, db, phrases, answer):
        """Add or correct one answer, retaining its other existing questions."""
        keys = [key(p) for p in phrases]
        if any(k in ONLINE_QUESTIONS for k in keys):
            raise ValueError("这句用于询问联网功能，请换一种普通问法。")
        marks = ",".join("?" for _ in keys)
        matches = db.execute(f"SELECT DISTINCT entry FROM phrases WHERE k IN ({marks})", keys).fetchall()
        if len(matches) > 1:
            raise ValueError("这些问法已经对应不同的回答。请分开教，或在桌面教学页整理。")
        entry = matches[0][0] if matches else None
        if entry is not None:
            previous = db.execute("SELECT text FROM phrases WHERE entry=? ORDER BY rowid", (entry,))
            phrases = [row[0] for row in previous] + phrases
        self._write(db, entry, phrases, answer)
        return entry is not None

    def remove(self, entry, expected=None):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._check_editor(db, entry, expected)
            db.execute("DELETE FROM entries WHERE id=?", (entry,))

    def entries(self):
        return self.snapshot()[1]

    @staticmethod
    def latest_exact(db, normalized):
        return db.execute("""SELECT e.answer FROM entries e JOIN phrases p ON p.entry=e.id
                             WHERE p.k=?""",(normalized,)).fetchone()

    def snapshot(self, db=None):
        if db is None:
            with closing(self.connect()) as conn:
                conn.execute("BEGIN")
                return self.snapshot(conn)
        revision = db.execute("SELECT rev FROM kb_version WHERE slot=1").fetchone()[0]
        rows = db.execute("SELECT e.id,e.answer,p.text FROM entries e JOIN phrases p ON p.entry=e.id ORDER BY e.id,p.rowid")
        result = {}
        for i, answer, phrase in rows:
            result.setdefault(i, ([], answer))[0].append(phrase)
        return revision, result

@dataclass
class Conversation:
    last: str = ""
    pending: int = 0
    history: tuple = ()
    city: str = ""
    topic: str = ""
    ask_city: bool = False
    day: int = 0
    astro: str = ""
    source: str = ""
    last_question: str = ""
    pending_record: tuple = ()
    revision: int = -1
    turn_snapshot: object = None
    matched_key: str = ""
    grounded: tuple = ()

def reconcile_history(state, lookup):
    known = dict(state.grounded)
    kept = []
    for question, answer in state.history:
        k = key(question)
        row = lookup(known.get(k,k))
        if row is not None:
            if answer == row[0] or row[0] == GREETING and answer == "嗨，我在。":
                kept.append((question,answer))
        elif k not in known:
            kept.append((question,answer))
    state.history = tuple(kept)
    state.grounded = tuple((key(q),known[key(q)]) for q,_ in kept if key(q) in known)

def track_grounding(state, question):
    current = {key(q) for q,_ in state.history}
    links = {k:v for k,v in state.grounded if k in current and k!=key(question)}
    if state.matched_key:
        links[key(question)] = state.matched_key
    state.grounded = tuple(links.items())

def reply(library, state, message):
    q = key(message[:500])
    revision, entries = state.turn_snapshot if state.turn_snapshot is not None else library.snapshot()
    state.turn_snapshot = None
    index = {key(p): i for i, (phrases, _) in entries.items() for p in phrases}
    if revision != state.revision:
        reconcile_history(state,lambda k: (entries[index[k]][1],) if k in index else None)
        state.revision = revision
    state.matched_key = ""
    candidate, state.pending = state.pending, 0
    offered, state.pending_record = state.pending_record, ()
    if q=="再说一次":
        return state.last or "我们刚开始聊天。你可以先说“你好”。"
    identity = identity_reply(q,state.last) or confirm_visitor_name(message,getattr(state,"nickname",""),getattr(state,"sender_display",""))
    if identity:
        result=identity
        state.topic,state.source,state.ask_city = "chat","",False
    elif candidate and q=="是":
        row = entries.get(candidate)
        if row and offered == (tuple(row[0]),row[1]):
            result = row[1]
            state.matched_key = key(row[0][0])
        else:
            result = "你刚确认的那条问答已经变过了。请把原问题再发一次，我按最新内容回答。"
    elif candidate and q=="不是":
        result = "明白。换个说法问我试试？"
    elif q=="帮助":
        result = "想聊什么都可以。要我上网，就说“搜一下……”；也可以直接问天气或新闻。"
    elif q in ONLINE_QUESTIONS:
        result = "可以呀。发“搜一下”加上关键词，我就会上网查；天气和新闻也可以直接问。"
    elif q in {"找个话题","换个话题"}:
        result = random.choice([topic for topic in TOPICS if topic != state.last])
    else:
        if q in index:
            state.matched_key = q
            result = entries[index[q]][1]
            if result==GREETING:result="嗨，我在。"
            state.ask_city=False;state.topic="chat";state.source=""
        elif q in {"来源","资料来源","出处","原文","给我链接","看看原文","来源呢","有来源吗"} and state.source:
            result=state.source
        else:
            result = clock(message)
            if result:
                state.ask_city=False;state.topic="time";state.source=""
            else:
                request=intent(message)
                if request and (not WEATHER.search(message) or request[0]=="news"):
                    result=lookup(state,*request)
                else:
                    result=forecast(state,message)
                    if result:state.source=""
            if not result:
                near = difflib.get_close_matches(q,index.keys(),n=1,cutoff=.86) if len(q)>=3 else []
                if near:
                    state.pending=index[near[0]]
                    phrases, answer = entries[state.pending]
                    state.pending_record = (tuple(phrases), answer)
                    result="你想问的是“"+entries[state.pending][0][0]+"”吗？回“是”或“不是”就好。"
                else:
                    result=discuss(state,message)
    with closing(library.connect()) as db:
        db.execute("BEGIN")
        current = db.execute("SELECT rev FROM kb_version WHERE slot=1").fetchone()[0]
        if current != revision and not identity:
            row = library.latest_exact(db, state.matched_key or q)
            if row:
                result = "嗨，我在。" if row[0]==GREETING else row[0]
            elif state.matched_key:
                result = "这条问答刚更新过，原来的回答已移除。可以再问我一次吗？"
            reconcile_history(state,lambda k: library.latest_exact(db,k))
            state.revision = current
    if not identity and mixes_speakers(result,getattr(state,"nickname","")):
        result = GUEST_ROLE
    state.last = result
    state.history=(*state.history[-3:],(message[:650],result[:850]))
    track_grounding(state,message)
    return result
