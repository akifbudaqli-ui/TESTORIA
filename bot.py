"""Testoria Telegram quiz botu.
GitHub-dakı sual fayllarından bir sual götürür və kanala Telegram quiz sorğusu kimi göndərir.
Heç bir əlavə paket lazım deyil (yalnız Python standart kitabxanası).
"""
import json, os, random, re, sys, time, urllib.request, urllib.parse

TOKEN      = os.environ.get("BOT_TOKEN", "")
CHANNEL    = os.environ.get("CHANNEL_ID", "")          # @kanal_adi və ya -100...
URLS       = [u.strip() for u in os.environ.get("QUESTION_URLS", "").split(",") if u.strip()]
GH_TOKEN   = os.environ.get("GH_READ_TOKEN", "")       # private repo üçün (lazım deyilsə boş qalsın)
INTERVAL   = int(os.environ.get("INTERVAL_MIN", "10")) # neçə dəqiqədən bir
PLAY_URL   = os.environ.get("PLAY_URL", "")
PROMO_EVERY = int(os.environ.get("PROMO_EVERY", "6"))  # hər neçə sualdan bir reklam mesajı
DRY_RUN    = os.environ.get("DRY_RUN") == "1"

# Müxtəlif formatlar üçün açar adları
Q_KEYS   = ["question", "sual", "text", "title", "q"]
OPT_KEYS = ["options", "variantlar", "variants", "answers", "cavablar", "choices"]
ANS_KEYS = ["correctAnswer", "answer", "correct", "dogru", "doğru", "correct_answer", "correctIndex", "correct_option", "cavab"]
EXP_KEYS = ["explanation", "izah", "explain", "comment"]
CAT_KEYS = ["name", "category", "kateqoriya", "bolme", "bölmə", "section"]

def pick(d, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "testoria-bot"})
    if GH_TOKEN and ("github" in url):
        req.add_header("Authorization", f"token {GH_TOKEN}")
        req.add_header("Accept", "application/vnd.github.raw")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8-sig"))

def normalize(raw, source):
    """Bir sual obyektini vahid formata salır. Uyğun deyilsə None qaytarır."""
    q = pick(raw, Q_KEYS)
    opts = pick(raw, OPT_KEYS)
    ans = pick(raw, ANS_KEYS)
    if not q or not opts or ans is None:
        return None
    if isinstance(opts, dict):            # {"A": "...", "B": "..."}
        keys = list(opts.keys())
        opts = [str(opts[k]) for k in keys]
        if isinstance(ans, str) and ans in keys:
            ans = keys.index(ans)
    opts = [re.sub(r"^\s*[A-Ja-j]\s*[\).:]\s+", "", " ".join(str(o).split())) for o in opts]
    # Düzgün cavab: indeks (0/1-dən), hərf (A/B/C) və ya variantın mətni ola bilər
    idx = None
    if isinstance(ans, bool):
        return None
    if isinstance(ans, int):
        idx = ans if 0 <= ans < len(opts) else None
    elif isinstance(ans, str):
        a = ans.strip()
        if a in opts:
            idx = opts.index(a)
        elif len(a) == 1 and a.upper() in "ABCDEFGHIJ":
            idx = "ABCDEFGHIJ".index(a.upper())
        elif a.isdigit():
            idx = int(a)
    if idx is None or not (0 <= idx < len(opts)):
        return None
    if not (2 <= len(opts) <= 10) or any(not o for o in opts):
        return None
    exp = pick(raw, EXP_KEYS)
    cat = pick(raw, CAT_KEYS)
    q = re.sub(r"^\s*\d+\s*[\.\)]\s*", "", " ".join(str(q).split()))
    return {"q": q, "opts": opts, "idx": idx,
            "exp": (str(exp).strip()[:200] if exp else None),
            "cat": (str(cat) if cat else source)}

def walk(data, source, out):
    """JSON-un içində harada olursa olsun sual obyektlərini tapır."""
    if isinstance(data, list):
        for x in data:
            walk(x, source, out)
    elif isinstance(data, dict):
        n = normalize(data, source)
        if n:
            out.append(n)
            return
        name = data.get("name") if isinstance(data.get("name"), str) else source
        for k, v in data.items():
            if isinstance(v, (list, dict)):
                walk(v, name, out)

SKIP_FILES = {"mock.json", "package.json", "package-lock.json"}

def load_all():
    qs = []
    if not URLS:  # URL verilməyibsə, repodakı bütün .json fayllarını oxu
        import glob
        for path in sorted(glob.glob(os.environ.get("QUESTION_DIR", ".") + "/*.json")):
            if os.path.basename(path) in SKIP_FILES:
                continue
            try:
                before = len(qs)
                with open(path, encoding="utf-8-sig") as f:
                    walk(json.load(f), os.path.basename(path)[:-5], qs)
                print(f"{path}: {len(qs) - before} sual")
            except Exception as e:
                print(f"XƏTA {path}: {e}", file=sys.stderr)
    for url in URLS:
        try:
            before = len(qs)
            walk(fetch(url), url.rsplit("/", 1)[-1], qs)
            print(f"{url}: {len(qs) - before} sual")
        except Exception as e:
            print(f"XƏTA {url}: {e}", file=sys.stderr)
    return qs

def tg(method, **params):
    if DRY_RUN:
        print(f"[DRY_RUN] {method}: {json.dumps(params, ensure_ascii=False)[:400]}")
        return {"ok": True}
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{TOKEN}/{method}", data, timeout=30) as r:
        return json.loads(r.read())

def main():
    seen, qs = set(), []
    for q in load_all():  # eyni sual bir neçə faylda varsa, bir dəfə saxla
        key = " ".join(q["q"].split()).lower()
        if key not in seen:
            seen.add(key); qs.append(q)
    print(f"Cəmi unikal sual: {len(qs)}")
    if not qs:
        sys.exit("Heç bir sual tapılmadı — QUESTION_URLS və faylın formatını yoxla.")
    # Vaxt "slotu": hər INTERVAL dəqiqə bir slot. Sabit qarışdırma ilə hər slot başqa sual verir,
    # bütün suallar bitənə qədər təkrar olmur — heç bir yaddaş faylı lazım deyil.
    slot = int(time.time() // (INTERVAL * 60))
    order = list(range(len(qs)))
    random.Random(len(qs)).shuffle(order)
    q = qs[order[slot % len(qs)]]

    opts = q["opts"][:]
    # Variantların yerini dəyişirik ki, doğru cavab həmişə eyni yerdə olmasın
    perm = list(range(len(opts)))
    random.Random(slot).shuffle(perm)
    shuffled = [opts[i] for i in perm]
    correct = perm.index(q["idx"])

    header = f"📚 {q['cat']}"
    fits = len(q["q"]) <= 300 and all(len(o) <= 100 for o in shuffled)
    if fits:
        poll_q, poll_opts = q["q"], shuffled
    else:
        # Sual və ya variantlar Telegram sorğusuna sığmır: əvvəlcə tam mətni mesaj kimi göndər,
        # sonra A/B/C/D variantlı sorğu.
        letters = "ABCDEFGHIJ"
        body = f"{header}\n\n❓ {q['q']}\n\n" + "\n".join(f"{letters[i]}) {o}" for i, o in enumerate(shuffled))
        tg("sendMessage", chat_id=CHANNEL, text=body[:4096])
        poll_q, poll_opts = "Yuxarıdakı sualın doğru cavabı hansıdır?", list(letters[:len(shuffled)])
    params = {"chat_id": CHANNEL, "question": poll_q, "options": json.dumps(poll_opts, ensure_ascii=False),
              "type": "quiz", "correct_option_id": correct, "is_anonymous": "true"}
    if q["exp"]:
        params["explanation"] = q["exp"]
    print(tg("sendPoll", **params))

    if PLAY_URL and PROMO_EVERY > 0 and slot % PROMO_EVERY == 0:
        text = ("📚 Bu cür daha çox sual, tam sınaq imtahanları və AI izahlar — Testoria tətbiqində!\n"
                f"👉 {PLAY_URL}")
        print(tg("sendMessage", chat_id=CHANNEL, text=text, disable_web_page_preview="true"))

if __name__ == "__main__":
    main()
