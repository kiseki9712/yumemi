"""Conversation teaching scoped by authenticated QQ group and sender."""
from contextlib import closing
from dataclasses import dataclass
import re
import time

from brain import Conversation, GREETING, key, reconcile_history
from yumemi_role import confirm_visitor_name, identity_reply
from qq_directory import display_name, install as install_directory


@dataclass
class MemberChat(Conversation):
    last_question_time: float = 0
    lesson_step: str = ""
    lesson_question: str = ""
    lesson_until: float = 0
    nickname: str = ""
    sender_display: str = ""
    chat_preference: str = ""
    lesson_answer: str = ""
    lesson_expected: tuple | None = None
    correction_target: str | None = None
    correction_shared: bool = False
    last_shared: bool = False
    last_global: bool = False
    local_version: tuple = ()


SPEAKER = r"(?P<who>我|大家|群里(?:有人|谁|大家)|有人|别人|谁)"
WHEN = r"(?:(?:我希望你在|我想让你在|你听到|你听见|听到|听见|请记住|记住|以后|下次|每次|只要|如果|假如|当)[，,：:\s]*)*"
TRIGGER = WHEN + SPEAKER + r"(?:再|跟你|向你|对你)?(?:说起|提到|问你|说|问|发)"
VERB = r"(?P<verb>问我|回复我|回答我|回我|回答|回复|回|说)"
PAIR = re.compile(TRIGGER + r"(?P<question>.+?)(?:[，,；;。\s]+(?:那)?(?:你)?|你)"
                  r"(?:就可以|就应该|应该|记得|可以|就要|就|要|直接|这样|这么)*" + VERB
                  + r"[：:\s]*(?P<answer>.*)", re.S)
SITUATION = re.compile(TRIGGER + r"(?P<question>.+?)(?:的时候|时)[，,\s]*(?:请)?(?:你)?(?:就|要|可以)?"
                       + VERB + r"[：:\s]*(?P<answer>.*)", re.S)
CORRECT = re.compile(r"(?:(?:不对|不是这样|不是这个意思|你答错了|刚才那句不太对)[，,。！!\s]*)?"
                     r"(?:我希望你(?:这样|这么)?(?:回答|回复|回|说)|你(?:可以|应该|应当|要)(?:这样|这么)?(?:回答|回复|说|回)|"
                     r"应该(?:回答|回复|说|回|是)|正确答案是|正确的说法是|改成|这样回|换成)[：:\s]*(.*)", re.S)
START = re.compile(r"(?:来|那)?(?:我(?:想|来|要)?教你|教你|我想让你学|我们(?:来)?练习)(?:怎么(?:跟我)?(?:对话|聊天|回答|说话)|"
                   r"一句(?:话)?|一个(?:新)?(?:问答|回答)|一种(?:新的?)?说法|对话|聊天)?(?:吧|好吗|好不好)?")
NICK = re.compile(r"(?:(?:你好|嗨|记住)[，,\s]+)?(?:我叫|我的(?:昵称|名字)是|(?:你)?(?:以后|今后)?(?:请)?(?:你)?(?:可以|就)?叫我)\s*[“「\"]?"
                  r"([\w·\- ]{1,20}?)[”」\"]?(?:就好(?:了)?|就行(?:了)?|吧)?[。！!~～]?")
NAME_QUERY = re.compile(r"(?:你(?:还)?(?:记得|知道))?(?:我(?:叫(?:什么(?:名字)?|啥)|是谁|的(?:名字|昵称|称呼)(?:是(?:什么|啥))?)|你(?:该|应该|怎么)称呼我)(?:吗|么|呢|来着)?")
ID_QUERY = re.compile(r"(?:告诉我|你知道)?我(?:在(?:这个|本)群)?的?(?:群成员|成员|群内)?(?:openid|id|标识)(?:是(?:多少|什么)|是多少号|多少|是什么来着)?(?:吗|呢)?", re.I)
STYLE = re.compile(r"(?:希望你|我希望你|以后请|以后|请你|你可以)(?:以后)?(?:跟我|和我|给我)?"
                   r"(?:说话|聊天|回复|回答)(?:时|的时候)?[，,\s]*(.{1,40})")
STYLE_WORDS = re.compile(r"简短|简洁|短一|短点|详细|温柔|轻松|随意|直接|反问|鼓励|幽默|像朋友|活泼")
HELP = "直接教我就好。比如“以后叫我阿泽”，或者“以后我说下课啦，你就回辛苦了”。也可以先说“我想教你一句话”，我来问。"


def unquote(text):
    text = text.strip()
    for left, right in (("“", "”"), ("「", "」"), ("‘", "’"), ('"', '"'), ("'", "'")):
        if text.startswith(left) and text.rstrip("。！!").endswith(right):
            return text.rstrip("。！!")[1:-1].strip()
    return text


def response_text(verb, text):
    raw = text.strip()
    answer = unquote(raw)
    if verb == "问我" and answer:
        if raw == answer and not answer.startswith(("你", "要不要", "有没有", "今天", "明天", "为什么", "怎么", "什么")):
            answer = "你" + answer
        if not answer.endswith(("?", "？")):
            answer = answer.rstrip("。！!") + "？"
    return answer


class MemberMemory:
    def __init__(self, library, appid):
        self.library, self.appid = library, appid
        with closing(library.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS qq_profile (
                app TEXT, grp TEXT, member TEXT, nickname TEXT NOT NULL DEFAULT '', style TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (app,grp,member))""")
            db.execute("""CREATE TABLE IF NOT EXISTS qq_local_reply (
                app TEXT, grp TEXT, audience TEXT, question TEXT, answer TEXT NOT NULL, teacher TEXT NOT NULL,
                PRIMARY KEY (app,grp,audience,question))""")
            db.execute("""CREATE TABLE IF NOT EXISTS qq_scope_version (
                app TEXT, grp TEXT, audience TEXT, rev INTEGER, PRIMARY KEY(app,grp,audience))""")
            install_directory(db)
            for table, column in (("qq_local_reply","audience"),("qq_profile","member"),("qq_directory","member")):
                for action in ("INSERT","UPDATE","DELETE"):
                    row = "OLD" if action=="DELETE" else "NEW"
                    db.execute(f"""CREATE TRIGGER IF NOT EXISTS ver_{table}_{action} AFTER {action} ON {table}
                        BEGIN INSERT INTO qq_scope_version VALUES({row}.app,{row}.grp,{row}.{column},1)
                        ON CONFLICT(app,grp,audience) DO UPDATE SET rev=rev+1; END""")

    def versions(self, db, who):
        return tuple(db.execute("""SELECT audience,rev FROM qq_scope_version
                 WHERE app=? AND grp=? AND audience IN (?, '') ORDER BY audience""",who))

    def exact(self, db, who, q):
        row = db.execute("""SELECT answer FROM qq_local_reply WHERE app=? AND grp=? AND audience IN (?, '')
                            AND question=? ORDER BY (audience=?) DESC LIMIT 1""",(*who,q,who[-1])).fetchone()
        return row or self.library.latest_exact(db,q)

    def current_answer(self, group, member, text, answer, state):
        who = self.appid, group, member
        with closing(self.library.connect()) as db:
            db.execute("BEGIN")
            versions = self.versions(db,who)
            global_rev = db.execute("SELECT rev FROM kb_version WHERE slot=1").fetchone()[0]
            if versions == state.local_version and global_rev == state.revision:
                return answer
            q = state.matched_key or key(text)
            row = self.exact(db,who,q)
            state.local_version, state.revision = versions, global_rev
            reconcile_history(state,lambda k:self.exact(db,who,k))
            if row:
                return "嗨，我在。" if row[0]==GREETING else row[0]
            return "这条问答刚刚变更了，可以把原问题再发一次吗？" if state.matched_key else answer

    def respond(self, group, member, mid, text, state):
        """Return (answer, teaching/identity turn). None delegates to normal chat."""
        who = self.appid, group, member
        event = (*who, mid)
        plain = text.strip(" \t\r\n。！!?？～~")
        normalized = key(plain)
        with closing(self.library.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state.turn_snapshot = None
            rev = db.execute("SELECT rev FROM kb_version WHERE slot=1").fetchone()[0]
            versions = self.versions(db,who)
            if versions != state.local_version or rev != state.revision:
                reconcile_history(state,lambda k:self.exact(db,who,k))
                state.local_version, state.revision = versions, rev
            profile = db.execute("SELECT nickname,style FROM qq_profile WHERE app=? AND grp=? AND member=?", who).fetchone()
            state.nickname, state.chat_preference = profile or ("", "")
            if not state.nickname:
                state.nickname = display_name(db, who)
            receipt = db.execute("SELECT answer FROM qq_teaching_receipt WHERE app=? AND grp=? AND member=? AND mid=?", event).fetchone()
            if receipt:
                state.last_question, state.last_question_time = "", 0
                return receipt[0], True

            def remember(result, question="", shared=False):
                db.execute("INSERT INTO qq_teaching_receipt VALUES(?,?,?,?,?)", (*event, result))
                state.lesson_step = ""
                state.lesson_answer = ""
                state.lesson_expected = None
                state.pending, state.pending_record = 0, ()
                reconcile_history(state,lambda k:self.exact(db,who,k))
                state.last_question = question
                state.last_question_time = time.monotonic() if question else 0
                state.last_shared = shared
                state.last_global = False
                return result, True

            def ask(step, question=""):
                state.lesson_step, state.lesson_question = step, question
                state.lesson_until = time.monotonic() + 300
                if step in {"answer","group_answer"}:
                    state.lesson_expected = db.execute("""SELECT answer,teacher FROM qq_local_reply
                        WHERE app=? AND grp=? AND audience=? AND question=?""",
                        (self.appid,group,"" if step=="group_answer" else member,key(question))).fetchone()
                if step == "question":
                    return "好呀，你希望我听到哪句话时这样回？", True
                return f"听到“{question}”时，你希望我怎么回？", True

            def save(question, answer, shared=False, draft=False):
                normalized_question = key(question)
                answer = answer.strip()
                if not normalized_question or len(question) > 120:
                    return ask("question")
                if ID_QUERY.fullmatch(normalized_question) or NAME_QUERY.fullmatch(normalized_question) or confirm_visitor_name(question,state.nickname,state.sender_display):
                    return "群成员 ID 由 QQ 提供。要改自己的称呼，直接告诉我“以后叫我……”就好。", True
                if identity_reply(normalized_question):
                    return "我会保留星野梦美的自我介绍。我们可以换一句日常对话来练习。", True
                if not answer or len(answer) > 1000:
                    return ask("group_answer" if shared else "answer", question)
                rule = (self.appid, group, "" if shared else member, normalized_question)
                if draft:
                    current = db.execute("SELECT answer,teacher FROM qq_local_reply WHERE app=? AND grp=? AND audience=? AND question=?",rule).fetchone()
                    if current != state.lesson_expected:
                        state.lesson_step = ""
                        return "你准备答案的时候，这条问答又被改过了。再告诉我一次你想保留的问法和回答吧。", True
                changed = db.execute("""INSERT INTO qq_local_reply VALUES(?,?,?,?,?,?)
                    ON CONFLICT(app,grp,audience,question) DO UPDATE SET answer=excluded.answer
                    WHERE teacher=excluded.teacher""", (*rule, answer, member)).rowcount
                if not changed:
                    return "这句群里的公共回答已经有人教过啦。你可以告诉我，你自己问时希望我怎么回。", True
                audience = "这个群里有人" if shared else "你"
                if len(question) + len(answer) > 90:
                    return remember(f"记住啦，以后{audience}说这句话，我就用你教的回复。",question,shared)
                return remember(f"记住啦。以后{audience}说“{question}”，我就回“{answer}”。",question,shared)

            if state.lesson_step and time.monotonic() > state.lesson_until:
                state.lesson_step = ""
            if state.lesson_step and normalized in {"算了", "不用了", "取消", "先不教了", "先聊别的"}:
                state.lesson_step = ""
                return "好啊，那我们接着聊。", True
            if state.lesson_step in {"confirm","group_confirm"}:
                shared = state.lesson_step == "group_confirm"
                state.lesson_step = ""
                if normalized in {"是","对","是的","对的","确认","保存","记住吧","就是这句"}:
                    return save(state.lesson_question, state.lesson_answer, shared, draft=True)
                if normalized in {"不是","不对","重新教"}:
                    return ask("group_answer" if shared else "answer",state.lesson_question)
            # A fresh instruction supersedes an unfinished lesson.
            if PAIR.fullmatch(text) or SITUATION.fullmatch(text) or START.fullmatch(plain):
                state.lesson_step = ""
            if state.lesson_step == "question":
                q = unquote(re.sub(r"^(?:当|如果|以后)?我(?:问你|说|问)", "", text).strip())
                return ask("answer", q) if key(q) and len(q) <= 120 else ask("question")
            if state.lesson_step == "correction_question":
                original = unquote(text)
                if not key(original) or len(original)>120:
                    return "请把要更正的原问题单独发给我，一句就好。", True
                ask("answer",original)
                state.lesson_step = "confirm"
                return f"你希望我听到“{original}”就回“{state.lesson_answer[:100]}”，对吗？", True
            if state.lesson_step in {"answer", "group_answer"}:
                shared = state.lesson_step == "group_answer"
                a = re.match(r"^(?:我希望你|你)(?:就|可以|这样|直接)*(?:回答|回复|回我|回|说)[：:\s]*(.+)$", text, re.S)
                if a:
                    return save(state.lesson_question, unquote(a[1]), shared, draft=True)
                if not re.search(r"[？?]|几点|天气|什么时候|怎么|什么|吗$|是谁",plain) and not text.endswith(("？","?")):
                    state.lesson_answer = unquote(text)
                    state.lesson_step = "group_confirm" if shared else "confirm"
                    return f"你希望我听到“{state.lesson_question}”就回“{text[:100]}”，对吗？", True
                state.lesson_step = ""
            if normalized == "教学帮助":
                return HELP, True
            identity = identity_reply(normalized, state.last) or confirm_visitor_name(text, state.nickname, state.sender_display)
            if identity:
                state.last_question, state.last_question_time = "", 0
                state.lesson_step, state.pending, state.pending_record = "", 0, ()
                state.topic, state.source, state.ask_city = "chat","",False
                state.matched_key = ""
                return identity, True
            if ID_QUERY.fullmatch(normalized):
                return f"你在这个群的成员 ID 是 {member}。", True
            if normalized in {"我的qq号", "我的qq号是多少", "你知道我的qq号吗", "我的qq号码是什么"}:
                return "QQ 给我的是你在这个群的成员 ID。你可以问我“我的群成员 ID 是什么”。", True
            if NAME_QUERY.fullmatch(normalized):
                if state.nickname:
                    return f"你是{state.nickname}呀。", True
                state.lesson_step, state.lesson_until = "name", time.monotonic() + 300
                return "我记得你的群账号，还没记过你的称呼。你想让我怎么叫你？", True
            segments = re.split(r"[，,。]\s*(?=(?:以后|今后)(?:你)?(?:就)?叫我)", plain)
            nick = NICK.fullmatch(segments[-1].replace("以后就叫我", "以后叫我"))
            if state.lesson_step == "name":
                state.lesson_step = ""
                if not nick and normalized not in {"你好","晚安","早安","谢谢","在吗"} and not re.search(r"怎么|什么|几点|天气|哪里|吗|是谁",text) and re.fullmatch(r"[\w·-]{1,12}", text):
                    nick = NICK.fullmatch("叫我" + text)
            if nick and not text.endswith(("？", "?")) and not re.search(r"^(?:了|不醒|不起|你|什么|啥)|(?:吗|呢|怎么办)$", nick[1]):
                name = nick[1].strip()
                db.execute("""INSERT INTO qq_profile(app,grp,member,nickname) VALUES(?,?,?,?)
                    ON CONFLICT(app,grp,member) DO UPDATE SET nickname=excluded.nickname""", (*who, name))
                state.nickname = name
                return remember(f"好呀，以后就叫你{name}。")

            style = STYLE.fullmatch(plain)
            if style and STYLE_WORDS.search(style[1]) and not text.endswith(("？", "?")):
                db.execute("""INSERT INTO qq_profile(app,grp,member,style) VALUES(?,?,?,?)
                    ON CONFLICT(app,grp,member) DO UPDATE SET style=excluded.style""", (*who, style[1]))
                state.chat_preference = style[1]
                return remember("记住啦，以后和你闲聊时我会留意。")

            description = re.sub(r"^(?:我(?:想|来|要)?教你(?:一句话)?|教你)[，,：:\s]+", "", text)
            pair = PAIR.fullmatch(description) or SITUATION.fullmatch(description)
            if pair:
                question = unquote(re.sub(r"(?:的时候|时)$", "", pair["question"].strip()))
                if pair["answer"].strip() in {"什么", "什么呢", "什么？", "什么?", "什么好", "什么好呢"}:
                    return ask("group_answer" if pair["who"] != "我" else "answer", question)
                return save(question, response_text(pair["verb"], pair["answer"]), pair["who"] != "我")

            correction = CORRECT.fullmatch(text)
            if correction and re.match(r"^你可以", text) and not re.search("[：:「“]", text) and re.search(r"(?:吗|么|什么|一下)[？?]?$|[？?]$", text):
                correction = None
            disagree = normalized in {"不对", "你答错了", "不是这个意思", "刚才那句不太对", "刚才那句答得不太对", "不该这么回"}
            if not state.lesson_step and (correction or disagree):
                target = state.last_question if state.correction_target is None else state.correction_target
                if not target:
                    if correction and correction[1].strip(" ：:，,。"):
                        state.lesson_step, state.lesson_until = "correction_question", time.monotonic()+300
                        state.lesson_answer = unquote(correction[1])
                        return "你想改我对哪句话的回复？把原问题单独发给我，我和你核对一下。", True
                    return ask("question")
                if correction and correction[1].strip(" ：:，,。"):
                    return save(target, unquote(correction[1]), state.correction_shared)
                return ask("group_answer" if state.correction_shared else "answer", target)
            if START.fullmatch(plain) or re.match(r"^(?:我(?:想|来|要)?教你(?:一下|一句话|怎么|如何)|教你[ ：:])", text):
                return ask("question")
            row = db.execute("""SELECT answer,audience,teacher FROM qq_local_reply WHERE app=? AND grp=?
                AND audience IN (?, '') AND question=? ORDER BY (audience=?) DESC LIMIT 1""",
                (*who, normalized, member)).fetchone()
            if row:
                state.matched_key = normalized
                state.last_global = False
                state.last_shared = row[1] == "" and row[2] == member
                return row[0], False
            state.last_shared = False
            state.turn_snapshot = self.library.snapshot(db)
            return None, False
