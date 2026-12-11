"""Explicit teaching commands for one paired QQ group and teacher."""
from contextlib import closing
import re
import secrets


COMMAND = re.compile(r"(绑定教学|教你|这样回)(?:[\s：:]+(.*))?", re.S)
HELP = "教新问答：教你 想问的问题 => 希望我说的话。多个问法用｜隔开。纠正你刚问的那句：这样回：新答案。每条都要 @我。"
FORMAT = "这样教我：教你 今天好累｜我今天好累 => 辛苦啦，想聊聊今天的事吗？"
UNBOUND = "请先在教学小群 @我发“绑定教学 绑定码”。绑定码在运行连接器的电脑窗口里。"


def command(text):
    if text in {"教学帮助", "解绑教学"}:
        return text, ""
    match = COMMAND.fullmatch(text)
    return (match[1], (match[2] or "").strip()) if match else None


class GroupTeaching:
    def __init__(self, library, appid):
        self.library = library
        self.appid = appid
        self.new_code()
        with closing(library.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS qq_teacher (app TEXT PRIMARY KEY, grp TEXT NOT NULL, member TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS qq_teaching_receipt (
                app TEXT NOT NULL, grp TEXT NOT NULL, member TEXT NOT NULL, mid TEXT NOT NULL, answer TEXT NOT NULL,
                PRIMARY KEY(app, grp, member, mid))""")

    def new_code(self):
        self.code = f"{secrets.randbelow(100_000_000):08d}"

    def owner(self, db):
        return db.execute("SELECT grp, member FROM qq_teacher WHERE app=?", (self.appid,)).fetchone()

    def instructions(self):
        with closing(self.library.connect()) as db:
            if self.owner(db):
                return "小群教学已绑定。在教学群 @机器人 发“教学帮助”即可查看教法。"
        return f"群里 @我就能聊天、起称呼和教回答。仅维护所有群共用的旧版知识库时才需要绑定教学，管理绑定码为 {self.code}。"

    def handle(self, action, group, member, mid, last_question):
        name, text = action
        identity = (self.appid, group, member, mid)
        with closing(self.library.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT answer FROM qq_teaching_receipt WHERE app=? AND grp=? AND member=? AND mid=?", identity).fetchone()
            if prior:
                return prior[0]
            owner = self.owner(db)
            if name == "这样回" and owner != (group, member):
                return None
            if name == "教学帮助":
                return HELP if owner == (group, member) else ("这个机器人已经绑定教学账号和小群。" if owner else UNBOUND)
            if name == "绑定教学":
                if owner:
                    return "你已经绑定，可以开始教我啦。" if owner == (group, member) else "我已经绑定了教学账号和小群。"
                if not re.fullmatch("[0-9]{8}", text) or not secrets.compare_digest(text, self.code):
                    return "绑定码不匹配。请使用当前连接器窗口显示的 8 位数字。"
                db.execute("INSERT INTO qq_teacher VALUES(?,?,?)", (self.appid, group, member))
                answer = "绑定好了！以后你在这个群教我的问答，其他群和桌面版也能用。发“教学帮助”看示例。"
            elif not owner:
                return UNBOUND
            elif owner != (group, member):
                return "只有绑定的教学账号在指定的小群里可以教我。"
            elif name == "解绑教学":
                db.execute("DELETE FROM qq_teacher WHERE app=?", (self.appid,))
                self.new_code()
                answer = "已解除教学绑定。以前教的问答仍然保留。"
            else:
                if name == "这样回":
                    if not last_question:
                        return "先 @我问一句，等我答完，再 @我发“这样回：你希望我说的话”。"
                    phrases = [last_question]
                    answer_text = text
                else:
                    pair = re.split(r"\s*(?:=>|＝＞|→)\s*", text, maxsplit=1)
                    if len(pair) != 2:
                        return FORMAT
                    phrases = [p.strip() for p in re.split(r"[|｜]", pair[0])]
                    answer_text = pair[1]
                if not 1 <= len(phrases) <= 12 or not all(phrases):
                    return "每次可以教 1 到 12 种问法，用｜隔开。"
                if any(command(p) for p in phrases):
                    return "教学口令用来操作知识库，请换一种普通问法。"
                # Let validation errors leave the transaction and roll back all edits.
                updated = self.library.teach_aliases(db, phrases, answer_text)
                answer = ("已改好" if updated else "记住啦") + f"！你可以再问我“{phrases[0]}”。"
            db.execute("INSERT INTO qq_teaching_receipt VALUES(?,?,?,?,?)", (*identity, answer))
        if name == "解绑教学":
            print(self.instructions(), flush=True)
        return answer
