"""
Token-level LID + CMI for romanized Hinglish finance comments.

Labels
    EN, HI_LATIN, HI_DEVA   -> content tokens, used in CMI
    NUM, PUNCT, EMOJI       -> language-independent, ignored
    AMBI                    -> anything that is "other" or ambiguous:
                               words in both languages (the, to, me ...),
                               unknown words the model is unsure about,
                               tickers, @mentions, #tags, $cashtags, URLs,
                               placeholders, alphanumerics (q3, nifty50)
                               AMBI is excluded from CMI and NOT guessed.

CMI = 100 * (1 - max(n_EN, n_HI) / N),  N = n_EN + n_HI
Posts with N < 3: cmi = 0, short_for_cmi = True.

Buckets
    mono    CMI = 0 (also posts with N < 3)
    low     0 < CMI <= 15
    medium  15 < CMI <= 35
    high    CMI > 35

Edit the CONFIG block near the bottom to set input/output files.

Install:  pip install wordfreq
Lexicons: Dataset/english_lexicon.txt (optional),
          Dataset/hindi_romanized_lexicon.txt
"""

import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pandas as pd


from wordfreq import top_n_list


# ------------------------------------------------------------------
# TOKENIZER
# ------------------------------------------------------------------

TOKEN_PATTERN = re.compile(
    r"""
    (?P<url>https?://\S+|www\.\S+)
  | (?P<placeholder><[^>]+>)
  | (?P<mention>@\w+)
  | (?P<hashtag>\#\w+)
  | (?P<cashtag>\$[A-Za-z][A-Za-z0-9.&\-]*)
  | (?P<deva>[\u0900-\u097F\u200c\u200d]+)
  | (?P<alnum>[A-Za-z]+\d+[A-Za-z0-9]*|\d+[A-Za-z]+[A-Za-z0-9]*)
  | (?P<word>[A-Za-z]+(?:['’][A-Za-z]+)?)
  | (?P<num>\d+(?:[.,]\d+)*)
  | (?P<other>\S)
    """,
    re.VERBOSE,
)

NUMBER_RE = re.compile(r"^\d+(?:[.,]\d+)*$")


def is_emoji(ch):
    c = ord(ch)
    return (
        0x1F300 <= c <= 0x1FAFF
        or 0x1F000 <= c <= 0x1F2FF
        or 0x2600 <= c <= 0x27BF
        or c in (0x2B50, 0x2B06, 0x2B07, 0x2764)
    )


def tokenize(text):
    """Returns list of (token, kind). kind is the regex group name."""
    out = []
    for m in TOKEN_PATTERN.finditer(text):
        out.append((m.group(0), m.lastgroup))
    return out


# ------------------------------------------------------------------
# LEXICONS
# ------------------------------------------------------------------

# Hindi function words and very common finance-chat words (romanized).
# EXTEND THIS (or supply the file). Coverage here drives accuracy.
HINDI_SEED = """
hai hain tha thi thay hoga hogi honge hota hoti hote ho hu hun
ka ki ke ko se mein me mei par pe per tak liye lie wala wali wale
ye yeh yah woh wo vo yahan wahan idhar udhar yaha waha
aur ya lekin magar par kyunki kyuki isliye toh tho bhi hi na nahi nahin nhi
mat abhi ab aaj kal parso phir fir jab tab kab kaise kaisa kaisi kya kyu kyun kyon kaun kahan kaha kidhar
kuch koi sab sabhi bahut bohot bahot zyada jyada kam thoda thodi bilkul
achha accha acha achi bura buri sahi galat pakka shayad zaroor jaroor
mera meri mere tera teri tere apna apni apne hamara hamari hamare tumhara aapka aapki aapke
uska uski uske iska iski iske unka unki unke inka inki inke
main mai hum ham tum tu aap woh unhe inhe use isse usse
kar karo karna karta karte karti kare kiya kiye kiya karenge karega karegi
raha rahe rahi rahega rahenge gaya gayi gaye jayega jayegi jaoge
lag lagta lagti lagte lagega lagegi laga lagi lage
dekh dekho dekhna dekhte dekha dekhenge samajh samjho samjha
le lo lena liya liye de do dena diya diye
bol bolo bolna bola bole bata batao bataya
aa aao aana aya aye aaya aaye aata aati aate
ja jao jana jata jati jate gaya
mil milega milegi mila mile milna
badh badhega badhegi badhta badhna badha
gir girega girna gira girta giri girne
upar neeche niche oopar andar bahar pehle pahle baad
khareed kharid kharidna kharidne khareedna kharido bech becho bechna bechne becha
nikal nikalo nikalna nikla nikle
ruk ruko rukna ruka ruke
bhai bhaiya bro yaar yar dost log logo sir ji madam
paisa paise rupaye rupay rupiya lakh crore karod
dhanda nafa nuksan nuksaan munafa
bhav bhaav kimat daam dam
mauka moka
sach jhooth jhuth
pata maloom
bas bass
wapas vapas
shuru khatam
pura poora puri
aise aisa aisi waise jaise jaisa jaisi
sirf keval
ek do teen char paanch
dhyan dhyaan
bhagwan bhagwaan
ummeed umeed
tension
mujhe tujhe hume humein tumhe tumhein aapko
mujhko tujhko
chahiye chahta chahte chahti chahiye
sakta sakte sakti sakega sakenge
paega paayega payega
rakho rakhna rakha rakhe
chal chalo chalna chalega chalegi chala chale chalta chalte
aisa kaisa
kyaa
wahi vahi yahi
jaldi dheere
sabko sabse
dono
saal mahina mahine din raat subah shaam
bhaiyo dosto
aapko
paas
tum
sab
ladki ladka
zindagi
laaye lana laya
""".split()

# Words that are legitimately both English and romanized Hindi.
# Resolved by context instead of lexicon priority.
AMBIGUOUS = {
    "the", "to", "me", "hi", "par", "per", "main", "do", "ho", "man", "are",
    "a", "us", "use", "was", "so", "at", "in", "or", "is", "sir", "pat", "bas",
    "ab", "tension", "bro",
}

# Hindi words that also exist in the English list but are NOT ambiguous
# in this domain; force them to HI.
FORCE_HI = {
    "hai", "hain", "tha", "thi", "kya", "nahi", "nahin", "bhai", "log", "kar",
    "ko", "ka", "ki", "ke", "se", "mat", "lag", "kam", "bhi", "toh", "aur",
    "mein", "yaar", "ji", "dam", "pura", "sab", "ek", "ya", "na", "phir",
    "ye", "yeh", "wo", "woh", "kal", "aaj", "abhi", "kab", "kaha", "kahan",
}


# Real Hindi words that also appear in large English frequency lists
# (names, loanwords, short strings). Forced to HI_LATIN.
FORCE_HI |= {
    "ise", "maine", "jahan", "jo", "har", "naa", "agar", "varna", "roz", "nau",
    "sau", "hoon", "hua", "hui", "hue", "hone", "kari", "beta", "didi", "bure",
    "bazaar", "bazar", "mandi", "sarkar", "beech", "dur", "dar", "haan", "han",
    "mast", "kamal", "bada", "bade", "naya", "ulta", "ghar", "gaon", "desh",
    "aadmi", "dil", "mili", "saka", "sake", "saki", "mang", "manga", "jeet",
    "haar", "hasta", "haste", "rona", "rota", "rote", "sona", "soya",
}

# Finance vocabulary that wordfreq may rank low.
FINANCE_EN = """
stoploss sl tgt target intraday swing breakout breakdown bullish bearish
nifty sensex dividend ipo fii dii demat rally correction futures options
call put strike expiry premium margin leverage multibagger penny smallcap
midcap largecap psu valuations valuation pe eps ebitda cagr yoy qoq
accumulate averaging avg long short squeeze volume resistance support
candle chart trend uptrend downtrend sideways consolidation gap
""".split()


def _load_file(path):
    words = set()
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            w = line.strip().lower()
            if w and not w.startswith("#"):
                words.add(w)
    return words


def load_lexicons(english_file=None, hindi_file=None, en_top_n=60000):
    if english_file and Path(english_file).exists():
        en = _load_file(english_file)
    elif top_n_list is not None:
        en = {w for w in top_n_list("en", en_top_n) if w.isalpha() and w.isascii()}
    else:
        en = set()
    en |= set(FINANCE_EN)

    hi = set(HINDI_SEED)
    if hindi_file and Path(hindi_file).exists():
        hi |= _load_file(hindi_file)
    return en, hi


# ------------------------------------------------------------------
# SPELLING NORMALISATION FOR ROMANIZED HINDI
# ------------------------------------------------------------------
# Romanized Hindi has no standard spelling: achha/acha/accha, nahi/nahin/nhi,
# bhaiii/bhai. Normalising both lexicon and token to the same key lets one
# lexicon entry cover many spellings.

def collapse_repeats(w):
    return re.sub(r"(.)\1+", r"\1", w)


def hindi_key(w):
    w = w.lower()
    w = re.sub(r"(.)\1{2,}", r"\1\1", w)       # elongation: bhaaaai -> bhaai
    w = w.replace("aa", "a").replace("ee", "i").replace("ii", "i")
    w = w.replace("oo", "u").replace("ou", "u")
    w = w.replace("ph", "f").replace("w", "v").replace("z", "j")
    w = re.sub(r"(?<=[bcdgjkpt])h", "", w)      # bh dh gh jh kh ph th -> b d g ...
    w = collapse_repeats(w)
    w = re.sub(r"(?<=[aeiou])n$", "", w)        # hain->hai, nahin->nahi, mein->mei
    return w


# ------------------------------------------------------------------
# CHARACTER N-GRAM CLASSIFIER (for words not in either lexicon)
# ------------------------------------------------------------------

def _ngrams(w, ns=(2, 3, 4)):
    s = f"^{w}$"
    for n in ns:
        for i in range(len(s) - n + 1):
            yield s[i:i + n]


class CharNB:
    """Tiny naive-Bayes EN-vs-HI classifier on character n-grams."""

    def __init__(self, en_words, hi_words):
        self.en = Counter()
        self.hi = Counter()
        for w in en_words:
            self.en.update(_ngrams(w))
        for w in hi_words:
            # also train on the normalised spelling so variants are covered
            self.hi.update(_ngrams(w))
            self.hi.update(_ngrams(hindi_key(w)))
        self.en_total = sum(self.en.values()) or 1
        self.hi_total = sum(self.hi.values()) or 1
        self.vocab = len(set(self.en) | set(self.hi)) or 1

    def score(self, w):
        """Mean per-ngram log-odds. > 0 leans Hindi, < 0 leans English."""
        grams = list(_ngrams(w))
        if not grams:
            return 0.0
        total = 0.0
        for g in grams:
            p_hi = (self.hi[g] + 1) / (self.hi_total + self.vocab)
            p_en = (self.en[g] + 1) / (self.en_total + self.vocab)
            total += math.log(p_hi / p_en)
        return total / len(grams)


# ------------------------------------------------------------------
# LID FOR ONE POST
# ------------------------------------------------------------------

class HinglishLID:
    def __init__(self, english_file=None, hindi_file=None, nb_threshold=0.35):
        self.en, self.hi = load_lexicons(english_file, hindi_file)
        self.hi_seed = set(HINDI_SEED)
        self.hi_keys = {hindi_key(w) for w in self.hi}
        self.nb = CharNB(self.en, self.hi)
        self.nb_threshold = nb_threshold

    def _label(self, tok, kind):
        """Returns (label, source)."""
        if kind in ("url", "placeholder", "mention", "hashtag", "cashtag", "alnum"):
            return "AMBI", kind
        if kind == "deva":
            return "HI_DEVA", "script"
        if kind == "num" or NUMBER_RE.match(tok):
            return "NUM", "regex"
        if kind == "other":
            if len(tok) == 1 and is_emoji(tok):
                return "EMOJI", "emoji"
            if all(unicodedata.category(c)[0] in "PS" for c in tok):
                return "PUNCT", "unicode"
            return "AMBI", "unicode"

        # Latin word
        w = tok.lower().replace("\u2019", "'")
        w_plain = re.sub(r"(.)\1{2,}", r"\1", w)   # soooo -> so, bhaaaai -> bhai

        for cand in (w, w_plain):
            if cand in AMBIGUOUS:
                return "AMBI", "ambiguous-word"
            if cand in FORCE_HI or cand in self.hi_seed:
                return "HI_LATIN", "lexicon"
            in_hi, in_en = cand in self.hi, cand in self.en
            if in_hi and in_en:
                return "AMBI", "both-lexicons"
            if in_hi:
                return "HI_LATIN", "lexicon"
            if in_en:
                return "EN", "lexicon"

        if len(w) > 2 and hindi_key(w) in self.hi_keys:
            return "HI_LATIN", "hindi-variant"

        if tok.isupper() and 2 <= len(tok) <= 8:      # TCS, SBI, HDFC
            return "AMBI", "ticker"
        if len(w) == 1:
            return "AMBI", "single-letter"

        score = self.nb.score(w_plain)
        if score >= self.nb_threshold:
            return "HI_LATIN", "ngram"
        if score <= -self.nb_threshold:
            return "EN", "ngram"
        return "AMBI", "ngram-unsure"

    def identify_language(self, text):
        return [
            {"token": t, "label": lab, "source": src}
            for t, k in tokenize(text)
            for lab, src in [self._label(t, k)]
        ]


# ------------------------------------------------------------------
# CMI + BUCKET
# ------------------------------------------------------------------

def calculate_cmi(tags, min_tokens=3):
    """
    Returns (cmi, short_for_cmi, n_en, n_hi, n_content, n_ambi)
    AMBI / NUM / PUNCT / EMOJI are excluded from N.
    """
    n_en = sum(1 for t in tags if t["label"] == "EN")
    n_hi = sum(1 for t in tags if t["label"] in ("HI_LATIN", "HI_DEVA"))
    n_ambi = sum(1 for t in tags if t["label"] == "AMBI")
    n = n_en + n_hi

    if n < min_tokens:
        return 0.0, True, n_en, n_hi, n, n_ambi
    cmi = round(100 * (1 - max(n_en, n_hi) / n), 4)
    return cmi, False, n_en, n_hi, n, n_ambi


def get_cmi_bucket(cmi, short_for_cmi):
    """
    mono    CMI = 0 (short posts included)
    low     0 < CMI <= 15
    medium  15 < CMI <= 35
    high    CMI > 35
    """
    if short_for_cmi or cmi == 0:
        return "mono"
    if cmi <= 15:
        return "low"
    if cmi <= 35:
        return "medium"
    return "high"


def compact_tags(tags):
    """'kaha/HI_LATIN last/EN the/AMBI ...' (smaller than JSON)"""
    return " ".join(f"{t['token']}/{t['label']}" for t in tags)


# ------------------------------------------------------------------
# CONFIG  -- edit these paths, then just run the script
# ------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]

INPUT_CSV = ROOT / "Dataset" / "moneycontrol_clean_deduplicated_3.csv"
OUTPUT_CSV = ROOT / "Dataset" / "moneycontrol_cmi_3.csv"

# Name of the column holding the comments. Set to None to auto-detect.
TEXT_COLUMN = "text_clean"

ENGLISH_LEXICON_FILE = ROOT / "Dataset" / "english_lexicon.txt"            # optional
HINDI_LATIN_LEXICON_FILE = ROOT / "Dataset" / "hindi_romanized_lexicon.txt"


# ------------------------------------------------------------------
# CSV INPUT / OUTPUT
# ------------------------------------------------------------------

def detect_text_column(df, requested_column=None):
    """Find the column containing comments/posts to analyse."""
    if requested_column:
        if requested_column not in df.columns:
            raise ValueError(
                f"Column '{requested_column}' not found. "
                f"Available columns: {', '.join(map(str, df.columns))}"
            )
        return requested_column

    common_names = ["text_clean", "text", "comment", "comments", "content",
                    "post", "message", "tweet", "review"]
    by_lower = {str(c).lower(): c for c in df.columns}
    for name in common_names:
        if name in by_lower:
            return by_lower[name]

    text_cols = [
        c for c in df.columns
        if pd.api.types.is_object_dtype(df[c]) or pd.api.types.is_string_dtype(df[c])
    ]
    if len(text_cols) == 1:
        return text_cols[0]

    raise ValueError(
        "Could not determine the comment column. Set TEXT_COLUMN in the CONFIG "
        f"block. Available columns: {', '.join(map(str, df.columns))}"
    )


def process_csv():
    if not INPUT_CSV.is_file():
        raise FileNotFoundError(f"Input CSV not found: {INPUT_CSV}")

    df = pd.read_csv(INPUT_CSV, encoding="utf-8-sig")
    if df.empty:
        raise ValueError("The input CSV has no data rows.")

    column = detect_text_column(df, TEXT_COLUMN)
    print(f"Loaded {len(df):,} rows from {INPUT_CSV}")
    print(f"Using '{column}' as the text column.")

    lid = HinglishLID(
        english_file=ENGLISH_LEXICON_FILE,
        hindi_file=HINDI_LATIN_LEXICON_FILE,
    )

    results = []
    total = len(df)
    for i, value in enumerate(df[column], start=1):
        text = "" if pd.isna(value) else str(value)

        tags = lid.identify_language(text)
        cmi, short, n_en, n_hi, n_content, n_ambi = calculate_cmi(tags)

        results.append({
            "lid_tags": compact_tags(tags),
            "cmi": cmi,
            "cmi_bucket": get_cmi_bucket(cmi, short),
            "short_for_cmi": short,
            "n_en": n_en,
            "n_hi": n_hi,
            "n_content": n_content,
            "n_ambi": n_ambi,
        })

        if i % 1000 == 0 or i == total:
            print(f"Processed {i:,}/{total:,}")

    out = pd.concat([df, pd.DataFrame(results, index=df.index)], axis=1)

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")

    print(f"\nSaved: {OUTPUT_CSV}")
    print("CMI buckets:")
    counts = out["cmi_bucket"].value_counts()
    for b in ("mono", "low", "medium", "high"):
        print(f"  {b:7s}: {int(counts.get(b, 0)):,}")


if __name__ == "__main__":
    process_csv()