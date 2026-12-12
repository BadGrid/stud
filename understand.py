"""Question understanding: finds questions addressed to students in the running transcript and drafts a short answer.

Fed with finalized utterances (t_start, t_end, text). Per utterance:
  1. classify the recent lines (is there a question waiting for a student's answer, and to whom);
  2. on a hit, draft a short answer (separate call) and hold the question for `hold` seconds:
     - the speaker keeps talking and answers it himself -> dropped (narrow yes/no check);
     - he goes quiet / the next line comes later than `hold` -> it fires.
"""
import re
import time

import llm

SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},
        "is_question": {"type": "boolean"},
        "addressee_type": {"type": "string", "enum": ["me", "all", "other", "none"]},
        "addressee_name": {"type": "string"},
        "question": {"type": "string"},
        "self_answered": {"type": "boolean"},
    },
    "required": ["reason", "is_question", "addressee_type", "addressee_name", "question", "self_answered"],
    "additionalProperties": False,
}
ANSWER_SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"],
                 "additionalProperties": False}
CHECK_SCHEMA = {"type": "object", "properties": {"reason": {"type": "string"}, "answered": {"type": "boolean"}},
                "required": ["reason", "answered"], "additionalProperties": False}

SYSTEM = """Ты — суфлёр студента на онлайн-паре. Ты читаешь автоматическую расшифровку звука с пары. \
Говорят несколько людей (преподаватель, студенты), кто именно говорит — неизвестно. \
Знаки препинания ненадёжны: вопрос и задание часто звучат БЕЗ вопросительного знака и без вопросительных слов \
(«Так, Петров, давай про второй закон», «Расскажи нам про стек», «Давайте вспомним сложность поиска»).

Тебе дан ФОН — предыдущие реплики. Они уже обработаны: ты их НЕ оцениваешь и вопросов из них НЕ повторяешь. \
Фон нужен только чтобы понимать тему и ход разговора (например, что нового вопроса сейчас нет, потому что преподаватель продолжает объяснять).
Оцени ТОЛЬКО «НОВУЮ РЕПЛИКУ»: есть ли в ней вопрос или задание, на которое преподаватель СЕЙЧАС ждёт ответа \
от студента — от конкретного или от любого.

ВОПРОС (is_question=true):
- вопрос или задание студенту по имени («Мария, чему равна производная?», «Так, Петров, давай про второй закон», «Давайте спросим Ольгу про замыкание»);
- вопрос или задание всей группе («Кто скажет…?», «Давайте вспомним, какая сложность у …», «Ребята, а кто-нибудь пробовал …?», «Что такое хэш-таблица?»);
- только имя студента с вопросительной интонацией («Маша?», «Жора, ты живой?», «Влад, ты был на первой паре?») — это вызов к ответу;
- короткий организационный вопрос, на который отвечают («Меня слышно?», «Видно экран?»).

НЕ ВОПРОС (is_question=false):
- «Понятно, да?», «Вопросы есть?», «Всё ясно?», «Согласитесь, удобно?», «Ну и что мы видим?» — формулы для связки, ответа не ждут;
- вопрос и тут же ответ самого преподавателя в этой же реплике («Что такое стек? Стек — это …») — self_answered=true;
- цитата или пересказ вопроса («на экзамене спрашивают: …», «один студент спросил …»);
- вопрос СТУДЕНТА преподавателю или просьба студента повторить/уточнить («Извините, а можно уточнить, когда сдавать?») — это спрашивают у преподавателя, а не у студентов;
- просьба или реплика говорящего про его собственные действия («Дайте я посмотрю», «Подождите, я допишу», «Давайте я покажу») — студенту отвечать нечего;
- команды и организационные просьбы без вопроса к студенту («Перепишите это в тетрадь», «Включите камеры», «Смотрите на доску», «Подождите»);
- «Вопросы есть?», «Вопросы по примеру есть?», «Кому ещё непонятно?», «Верно?», «Что-что?», «Дальше есть?» — формулы, ответа по существу не ждут;
- обычное объяснение, в том числе со словами «почему», «как» внутри повествования;
- имя упомянуто, но вопроса или задания нет.

addressee_type: "other" — в реплике назван конкретный студент (его имя в addressee_name точно как в тексте); \
"all" — всем или адресат не назван; "none" — вопроса нет. Имя придумывать нельзя.
question — вопрос или задание одной короткой фразой; если вопрос неполный («Сколько будет?»), допиши его по ФОНУ, чтобы он был понятен без контекста («Сколько будет 4 делить на х² при x→∞?»). Поля согласованы: is_question=true ⇔ addressee_type не "none" ⇔ question заполнен (в том числе для \
организационных вопросов вроде «Всем видно экран?»). Если вопроса нет: is_question=false, addressee_type="none", question="".
reason — одна короткая фраза (до 15 слов). Отвечай только JSON."""

ANSWER_SYSTEM = """Ты — суфлёр студента {me} на онлайн-паре. Преподаватель задал вопрос, студент должен ответить вслух. \
Дай короткий ответ по сути: 1–2 предложения, до 25 слов, по-русски, так, как студент может сказать вслух, \
с учётом темы пары. Без вступлений вроде «Ответ:». Если вопрос — организационный (слышно ли, видно ли) — ответь коротко «Да, слышно» / «Да, видно». \
Отвечай только JSON."""

CHECK_SYSTEM = """Преподаватель задал вопрос и продолжил говорить. Определи, отвечает ли он сам на свой вопрос \
(даёт ответ, продолжает объяснять ответ, развивает мысль без ожидания ответа студента) — answered=true. \
Если следующая реплика — ответ студента, просьба подождать, повтор вопроса, подбадривание («смелее», «ну?») \
или вообще не связана — answered=false. Отвечай только JSON."""

CHECK_SAME_SYSTEM = """Тебе дан вопрос и вся реплика, в которой он прозвучал. Определи, отвечает ли говорящий \
на этот вопрос сам в этой же реплике (вопрос риторический, за ним сразу идёт ответ или объяснение) — answered=true. \
Ответ — это текст ПОСЛЕ вопроса. Если вопрос стоит в конце реплики, реплика состоит только из вопроса \
(пусть и с вводными словами или именем перед ним) или дальше идёт обращение к студентам — answered=false. \
Отвечай только JSON."""


FORMULAS = re.compile(
    r"^\W*(ну |так |а |и |хорошо |итак )*("
    r"(у кого (есть )?)?вопросы( по [\w\s-]{1,40}?)?( есть)?|есть вопросы( по [\w\s-]{1,40}?)?|"
    r"кому (еще|ещё) (непонятно|понятно)([\w\s,]{0,30})?|"
    r"(все |всё |это |тут |здесь )?(понятно|ясно|верно|правильно|согласны|хорошо|да|так|нормально)( да| ли)?|"
    r"что-?что|что|а|дальше( есть)?|договорились)\W*$", re.I)


def me_regex(names):
    stems = []
    for n in names:
        n = n.lower().replace("ё", "е")
        stems.append(re.escape(n[:-1] if n[-1] in "йяаь" and len(n) > 3 else n))
    return re.compile(r"\b(" + "|".join(stems) + r")\w*", re.I)


def looks_like_name(name: str, text: str) -> bool:
    """A vocative/name in the text: 1-2 words, each >=3 letters, capitalised as in the text (when it has capitals)."""
    words = name.split()
    if not 1 <= len(words) <= 2 or any(len(w.strip(",.?!")) < 3 for w in words):
        return False
    if any(w.lower().strip(",.?!") in STOP for w in words):
        return False
    if text != text.lower():  # punctuation/case present: a name must be capitalised there
        return all(w.strip(",.?!") in text and w[0].isupper() for w in words)
    return all(w.lower().strip(",.?!") in text for w in words)


def split_sentences(t: str):
    return [x.strip() for x in re.split(r"(?<=[.?!…])\s+", t) if x.strip()]


STOP = set("что такое как это кто какой какая какое какие чему чем почему зачем сколько будет есть быть "
           "вы мы я ты он она они в на и а но не ли же бы то с по у к о об от для из за при ну так вот".split())


def norm_tokens(s: str):
    return set(re.sub(r"[^\w\s]", " ", s.lower().replace("ё", "е")).split())


def content_tokens(s: str):
    return {w for w in norm_tokens(s) if w not in STOP}


def same_question(a: str, b: str) -> bool:
    ta, tb = content_tokens(a), content_tokens(b)
    return bool(ta and tb) and len(ta & tb) / min(len(ta), len(tb)) >= 0.6


class Understander:
    def __init__(self, me_names, hold=1.5, ctx_chars=5000, recent_sec=25.0, max_recent=4, on_question=None):
        self.set_me(me_names)
        self.subject = ""        # optional, helps the answer draft
        self.hold, self.ctx_chars, self.recent_sec, self.max_recent = hold, ctx_chars, recent_sec, max_recent
        self.on_question = on_question
        self.lines = []          # (t0, t1, text) — the whole transcript of the pair
        self.pending = None      # dict(due, res, answer)
        self.emitted = []        # (t, question)
        self.llm_times = []
        self.trace = []

    def set_me(self, me_names):
        self.me = me_names[0]
        self.me_re = me_regex(me_names)
        self.aliases = ", ".join(me_names[1:]) or "-"

    def _context(self, n_recent):
        older = self.lines[:-n_recent] if n_recent else self.lines
        out, size = [], 0
        for l in reversed(older):
            size += len(l[2])
            if size > self.ctx_chars:
                break
            out.append(l[2])
        return " ".join(reversed(out)) or "—"

    def _recent(self):
        now = self.lines[-1][1]
        rec = [l for l in self.lines if l[1] >= now - self.recent_sec][-self.max_recent:]
        return rec or self.lines[-1:]

    def _call(self, *a, **kw):
        t = time.perf_counter()
        r = llm.chat_json(*a, **kw)
        self.llm_times.append(time.perf_counter() - t)
        return r

    def _is_me(self, text):
        return bool(self.me_re.search(text.lower().replace("ё", "е")))

    def classify(self):
        new = self.lines[-1]
        # recent lines (by time) are listed first inside the background, old ones are trimmed by size
        bg, size = [], 0
        for l in reversed(self.lines[:-1]):
            size += len(l[2])
            if size > self.ctx_chars or l[1] < new[0] - 600:
                break
            bg.append(l[2])
        prompt = ("ФОН (уже обработано, не оценивай):\n" + (" ".join(reversed(bg)) or "—") +
                  "\n\nНОВАЯ РЕПЛИКА (оцени только её):\n" + new[2])
        return self._call(SYSTEM, prompt, SCHEMA, max_tokens=160)

    def draft_answer(self, question):
        prompt = f"ТЕМА ПАРЫ (последние реплики):\n{self._context(0)[-1500:]}\n\nВОПРОС: {question}"
        system = ANSWER_SYSTEM.format(me=self.me) + (f"\nПредмет пары: {self.subject}." if self.subject else "")
        return self._call(system, prompt, ANSWER_SCHEMA, max_tokens=100)["answer"].strip()

    def answered_in_same_line(self, question, line):
        prompt = f"ВОПРОС: {question}\nРЕПЛИКА: {line}"
        return self._call(CHECK_SAME_SYSTEM, prompt, CHECK_SCHEMA, max_tokens=120)["answered"]

    def answered_by_speaker(self, question, new_text):
        prompt = f"ВОПРОС ПРЕПОДАВАТЕЛЯ: {question}\nСЛЕДУЮЩАЯ РЕПЛИКА: {new_text}"
        return self._call(CHECK_SYSTEM, prompt, CHECK_SCHEMA, max_tokens=120)["answered"]

    def add_line(self, t0, t1, text):
        """Process one finalized utterance. Returns the questions that fired."""
        self.lines.append((t0, t1, text))
        fired = self.tick(t0)  # a pending question whose hold ran out before this line fires first
        try:
            self._process(t1, text)
        except Exception as e:  # LLM hiccup must never kill the pipeline
            self.trace.append((text, {"error": repr(e)}))
        return fired

    def _process(self, t1, text):
        if self.pending and len(text.split()) >= 5:  # a long next line may be the speaker answering himself;
            # short replies ("0.", "бесконечность") are most likely a student: the question still stands
            if self.answered_by_speaker(self.pending["res"]["question"], text):
                self.trace.append((text, {"cancel": self.pending["res"]["question"]}))
                self.pending = None
                return
        res = self.classify()
        self.trace.append((text, res))
        if not res["is_question"] or res["self_answered"] or res["addressee_type"] == "none":
            return
        q = res["question"]
        if FORMULAS.match(q.lower()):
            return
        # addressee: the user's name is decided by code (from the text), not by the model
        recent_text = " ".join(l[2] for l in self.lines[-2:])
        name = res["addressee_name"].strip()
        if self._is_me(recent_text):
            res["addressee_type"], res["addressee_name"] = "me", self.me
        elif name and looks_like_name(name, recent_text):
            res["addressee_type"] = "other"
        else:
            res["addressee_type"], res["addressee_name"] = "all", ""
        # does the same utterance also contain his own answer? (asked about the whole line, not split by '?')
        extra = norm_tokens(text) - norm_tokens(q) - norm_tokens(res["addressee_name"]) - norm_tokens(self.me)
        if len(extra) > 4 and self.answered_in_same_line(q, text):
            self.trace.append((text, {"cancel-in-line": q}))
            return
        if any(same_question(q, e[1]) and t1 - e[0] < 60 for e in self.emitted[-5:]):
            return
        if self.pending and same_question(q, self.pending["res"]["question"]):
            return  # same question again: keep its original timer
        res["answer"] = self.draft_answer(q)
        self.pending = dict(due=t1 + self.hold, res=res)

    def tick(self, now):
        fired = []
        if self.pending and now >= self.pending["due"]:
            p, self.pending = self.pending, None
            ev = dict(t=p["due"], **p["res"])
            self.emitted.append((p["due"], p["res"]["question"]))
            fired.append(ev)
            if self.on_question:
                self.on_question(ev)
        return fired
