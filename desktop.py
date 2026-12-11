import sqlite3
import tkinter as tk
from threading import Thread
from queue import Queue, Empty
from tkinter import ttk, messagebox, filedialog
from pathlib import Path
from tkinter.scrolledtext import ScrolledText
from brain import Conversation, Library, reply, GREETING
from vision import RecentPictures, FOLLOWUP, VisionError, describe, read_file

class Window:
    def __init__(self, root, library):
        self.root, self.lib = root, library
        self.state, self.selected, self.last = Conversation(last=GREETING), None, ""
        self.edit_base = self.attachment = None
        self.pictures = RecentPictures()
        root.title("星野梦美 · 聊天与教学")
        root.geometry("810x600")
        root.minsize(630, 455)
        root.option_add("*Font", "{Microsoft YaHei UI} 11")
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(expand=True, fill="both", padx=14, pady=14)
        chat, teach = ttk.Frame(self.tabs,padding=12), ttk.Frame(self.tabs,padding=12)
        self.tabs.add(chat,text="  聊天  ")
        self.tabs.add(teach,text="  教星野梦美  ")
        self.history=ScrolledText(chat, wrap="word", state="disabled", padx=12,pady=10)
        self.history.pack(expand=True,fill="both")
        self.history.tag_config("星野梦美", foreground="#186450")
        self.history.tag_config("我", foreground="#315d88")
        bar=ttk.Frame(chat); bar.pack(fill="x",pady=(10,0))
        self.input=ttk.Entry(bar); self.input.pack(side="left",fill="x",expand=True)
        self.picture_button=ttk.Button(bar,text="选图片",command=self.pick_picture)
        self.picture_button.pack(side="left",padx=3)
        self.send_button=ttk.Button(bar,text="发送",command=self.send)
        self.send_button.pack(side="left",padx=5)
        self.busy=False
        ttk.Button(bar,text="教它这句",command=self.teach_last).pack(side="left")
        self.input.bind("<Return>",lambda e:self.send())
        self.history.tag_config("opening", font=("Microsoft YaHei UI",11,"bold"))
        self.show("星野梦美",GREETING)
        self.input.focus_set()

        left=ttk.Frame(teach); left.pack(side="left",fill="y",padx=(0,12))
        ttk.Label(left,text="已学会的问答").pack(anchor="w")
        self.items=tk.Listbox(left,width=20,exportselection=False)
        self.items.pack(expand=True,fill="both",pady=6)
        self.items.bind("<<ListboxSelect>>",self.select)
        ttk.Button(left,text="新建问答",command=self.new).pack(fill="x")
        right=ttk.Frame(teach); right.pack(expand=True,fill="both")
        ttk.Label(right,text="别人可能怎么问？每行写一种问法").pack(anchor="w")
        self.forms=ScrolledText(right,wrap="word",height=4); self.forms.pack(fill="both",expand=True,pady=(5,10))
        ttk.Label(right,text="希望星野梦美怎样回答？").pack(anchor="w")
        self.answer=ScrolledText(right,wrap="word",height=6);self.answer.pack(fill="both",expand=True,pady=5)
        buttons=ttk.Frame(right);buttons.pack(fill="x")
        ttk.Button(buttons,text="保存问答",command=self.save).pack(side="left")
        ttk.Button(buttons,text="试问这条",command=self.try_entry).pack(side="left",padx=5)
        ttk.Button(buttons,text="删除这条",command=self.delete).pack(side="right")
        self.status=tk.StringVar()
        ttk.Label(right,textvariable=self.status).pack(anchor="w",pady=5)
        self.reload()

    def show(self,who,text):
        self.history.configure(state="normal")
        self.history.insert("end",who+"\n",who)
        self.history.insert("end",text+"\n\n",("opening",) if who=="星野梦美" and text==GREETING else ())
        self.history.configure(state="disabled"); self.history.see("end")

    def pick_picture(self):
        if self.attachment:
            self.attachment = None
            self.picture_button.configure(text="选图片")
            return
        path = filedialog.askopenfilename(title="选一张图片给星野梦美",filetypes=[("图片","*.jpg *.jpeg *.png *.webp *.gif *.bmp")])
        if path:
            self.attachment = Path(path)
            self.picture_button.configure(text="移除图 "+self.attachment.name[:12])
            self.input.focus_set()

    def send(self):
        question=self.input.get().strip()
        attachment=self.attachment
        if (question or attachment) and not self.busy:
            self.attachment=None;self.picture_button.configure(text="选图片",state="disabled")
            self.last=question;self.input.delete(0,"end");self.show("我",(f"〔图片：{attachment.name}〕\n" if attachment else "")+question)
            self.busy=True;self.send_button.configure(text="思考中…",state="disabled")
            answers=Queue()
            def compute():
                try:
                    if attachment or FOLLOWUP.search(question):
                        if attachment:
                            self.pictures.items.pop("desktop",None)
                        picture=read_file(attachment) if attachment else self.pictures.get("desktop")
                        if picture is None: raise VisionError("请先选一张图片，再告诉我想看哪里。")
                        answer=describe(picture,question)
                        self.pictures.put("desktop",picture)
                        self.state.topic,self.state.source,self.state.last="vision","",answer
                        self.state.pending,self.state.ask_city=0,False
                        self.state.history=(*self.state.history[-3:],(question or "请看这张图片",answer[:850]))
                        answers.put(answer)
                    else:
                        answers.put(reply(self.lib,self.state,question))
                except VisionError as exc: answers.put(str(exc))
                except Exception: answers.put("刚才处理这句话时遇到了问题。可以换个说法，或者把问题分成两步再试。")
            def poll():
                try: answer=answers.get_nowait()
                except Empty:
                    self.root.after(80,poll);return
                self.show("星野梦美",answer);self.busy=False
                self.send_button.configure(text="发送",state="normal")
                self.picture_button.configure(state="normal")
            Thread(target=compute,daemon=True).start()
            self.root.after(80,poll)

    def reload(self):
        self.records=self.lib.entries()
        self.ids=list(self.records)
        self.items.delete(0,"end")
        for phrases,_ in self.records.values():
            self.items.insert("end",phrases[0])
        if self.selected in self.records:
            row=self.ids.index(self.selected);self.items.selection_set(row);self.items.see(row)

    def fill(self,phrases,answer):
        for widget,text in [(self.forms,"\n".join(phrases)),(self.answer,answer)]:
            widget.delete("1.0","end");widget.insert("1.0",text)

    def select(self,event=None):
        sel=self.items.curselection()
        if sel:
            self.selected=self.ids[sel[0]];self.edit_base=self.records[self.selected];self.fill(*self.edit_base);self.status.set("")

    def new(self):
        self.selected=self.edit_base=None;self.items.selection_clear(0,"end");self.fill([],"");self.status.set("");self.forms.focus_set()

    def teach_last(self):
        self.tabs.select(1);self.new();self.forms.insert("1.0",self.last);self.answer.focus_set()

    def save(self):
        try:
            self.selected=self.lib.save(self.selected,self.forms.get("1.0","end").splitlines(),self.answer.get("1.0","end"),expected=self.edit_base)
        except (ValueError,sqlite3.Error) as exc:
            self.reload();messagebox.showerror("保存问答",str(exc));return
        self.reload();self.edit_base=self.records[self.selected];self.status.set("已学会，点击“试问这条”就能检验。")

    def try_entry(self):
        if self.selected not in self.records:
            self.status.set("请先保存问答。");return
        self.tabs.select(0);self.input.delete(0,"end");self.input.insert(0,self.records[self.selected][0][0]);self.send();self.input.focus_set()

    def delete(self):
        if self.selected is not None and messagebox.askyesno("删除问答","删除这条回答和它的所有问法？"):
            try:self.lib.remove(self.selected,expected=self.edit_base)
            except (ValueError,sqlite3.Error) as exc:
                self.reload();messagebox.showerror("删除问答",str(exc));return
            self.new();self.reload()

if __name__=="__main__":
    root=tk.Tk()
    try:
        Window(root,Library())
    except (OSError,sqlite3.Error) as exc:
        messagebox.showerror("打开知识库失败","请将程序放在可写的文件夹。\n"+str(exc));root.destroy()
    else:
        root.mainloop()
