"""Name helpers: pinyin detection, foreign-line stripping, the glossary model.

Everything here is pure text work — no file, no lock, no LLM — so the mixins
in ``store.py`` and ``analysis.py`` can share it.
"""


import json
import os
import re
import threading
import time
import unicodedata
import logging
from dataclasses import dataclass, field, asdict

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_PINYIN_SYLLABLES = set(
    """
    a ai an ang ao ba bai ban bang bao bei ben beng bi bian biao bie bin bing bo bu
    ca cai can cang cao ce cen ceng cha chai chan chang chao che chen cheng chong chou
    chu chua chuai chuan chuang chui chun chuo ci cong cou cu cuan cui cun cuo
    da dai dan dang dao de dei den deng di dia dian diao die ding diu dong dou du
    duan dui dun duo e ei en eng er fa fan fang fei fen feng fo fou fu
    ga gai gan gang gao ge gei gen geng gong gou gu gua guai guan guang gui gun guo
    ha hai han hang hao he hei hen heng hong hou hu hua huai huan huang hui hun huo
    ji jia jian jiang jiao jie jin jing jiong jiu ju juan jue jun
    ka kai kan kang kao ke ken keng kong kou ku kua kuai kuan kuang kui kun kuo
    la lai lan lang lao le lei leng li lia lian liang liao lie lin ling liu long lou
    lu luan lun luo lv lve ma mai man mang mao me mei men meng mi mian miao mie min
    ming miu mo mou mu na nai nan nang nao ne nei nen neng ni nian niang niao nie
    nin ning niu nong nu nuan nuo nv nve o ou pa pai pan pang pao pei pen peng pi
    pian piao pie pin ping po pou pu qi qia qian qiang qiao qie qin qing qiong qiu
    qu quan que qun ran rang rao re ren reng ri rong rou ru rua ruan rui run ruo
    sa sai san sang sao se sen seng sha shai shan shang shao she shei shen sheng shou
    shu shua shuai shuan shuang shui shun shuo si song sou su suan sui sun suo
    ta tai tan tang tao te tei teng ti tian tiao tie ting tong tou tu tuan tui tun tuo
    wa wai wan wang wei wen weng wo wu xi xia xian xiang xiao xie xin xing xiong xiu
    xu xuan xue xun ya yan yang yao ye yi yin ying yo yong you yu yuan yue yun
    za zai zan zang zao ze zei zen zeng zha zhai zhan zhang zhao zhe zhei zhen zheng
    zhi zhong zhou zhu zhua zhuai zhuan zhuang zhui zhun zhuo zi zong zou zu zuan
    zui zun zuo
    """.split()
)
_VN_COMMON_SYLLABLES = set(
    """
    a an ba bo ca cha da ga ha hai ia la ma na nga nha pa sa ta va xa
    """.split()
)
_VN_COMMON_PINYIN = _PINYIN_SYLLABLES & _VN_COMMON_SYLLABLES
_NAME_CANDIDATE_RE = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2}\b")
_MIXED_GARBLE_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+[ \u00a0]?[A-Za-zÀ-ỹ]+"
    r"|[A-Za-zÀ-ỹ]+[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+"
)
_LATIN_RE = re.compile(r"[A-Za-zÀ-ỹ]")
RELATION_HEAD = "Relationships (quan hệ — global, must follow consistently):"
def has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))
_CJK_NAME_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{2,}")
PROMPT_TEMPLATE_NAMES = frozenset(
    {"王小明", "Vương Tiểu Minh", "Wang Xiao Ming", "Trương Tam", "张三"}
)
LEGACY_PROMPT_EXAMPLE_NAMES = frozenset(
    {"白清夏", "Bạch Thanh Hạ", "陆远秋", "Lục Viễn Thu"}
)
def _token_surfaces(token: str) -> list[str]:
    surfaces = list(_CJK_NAME_RE.findall(token))
    if "=" in token:
        for side in token.split("="):
            side = side.strip().strip("()[]\"'")
            if side and side not in surfaces:
                surfaces.append(side)
    return surfaces
def _token_is_foreign(token: str, is_foreign) -> bool:
    if any(is_foreign(surface) for surface in _token_surfaces(token)):
        return True
    # A bare Vietnamese token ("Vương Tiểu Minh") is a name too — but only the
    # caller knows whether it is one of his, so ask only when nothing else
    # could be meant: no pair and no Chinese to judge.
    stripped = token.strip()
    if stripped and "=" not in stripped and not has_cjk(stripped):
        return is_foreign(stripped)
    return False
def _line_is_foreign(line: str, is_foreign) -> bool:
    if any(is_foreign(name) for name in _CJK_NAME_RE.findall(line)):
        return True
    if any(name in line for name in PROMPT_TEMPLATE_NAMES):
        return True
    # Address/relationship line: 'A -> B: xung ho' — either side may be written
    # in Vietnamese only, so ask the caller about the bare names.
    if "->" in line:
        for side in line.replace("->", "\n").split("\n"):
            side = side.split(":", 1)[0].strip()
            if side and _token_is_foreign(side, is_foreign):
                return True
    return False
def names_absent_from_source(text: str, source_text: str) -> list[str]:
    """Chinese names written in *text* that never occur in *source_text*."""
    seen: list[str] = []
    for name in _CJK_NAME_RE.findall(text or ""):
        if name not in (source_text or "") and name not in seen:
            seen.append(name)
    return seen
def strip_names(llm_output: str, is_foreign) -> str:
    """Remove the names of an analysis for which ``is_foreign(name)`` is true.

    Section-1 pairs are dropped one by one (an analysis that named two real
    characters and copied a template name still keeps the two real ones); any
    other line is dropped whole, because a rule about a character that does
    not belong to the chapter is noise either way.
    """
    if not llm_output:
        return llm_output

    kept: list[str] = []
    for line in llm_output.splitlines():
        stripped = line.strip()
        low = stripped.lower()
        is_pair_list = (low.startswith("1)") or low.startswith("characters")) and (
            "=" in stripped or "," in stripped
        )
        if not is_pair_list:
            if _line_is_foreign(line, is_foreign):
                logging.info("Dropping analysis line: it names a non-character")
                continue
            kept.append(line)
            continue
        # The pair list may or may not be introduced by a colon
        # ("1) 白清夏=Bạch Thanh Hạ, …" vs "1) Characters: 白清夏=…").
        colon = stripped.find(":")
        if colon >= 0:
            prefix, rest = stripped[: colon + 1], stripped[colon + 1 :]
        else:
            marker = re.match(r"^\s*(?:\d\s*\)|characters\b[^,;]*)", stripped, re.IGNORECASE)
            cut = marker.end() if marker else 0
            prefix, rest = stripped[:cut], stripped[cut:]
        tokens = rest.split(",")
        survivors = [tok for tok in tokens if not _token_is_foreign(tok, is_foreign)]
        if len(survivors) == len(tokens):
            kept.append(line)
            continue
        logging.info("Dropping analysis names: not characters here")
        rest = ",".join(survivors).strip().strip(",").strip()
        if rest:
            kept.append(f"{prefix} {rest}".strip())
    return "\n".join(kept)
def strip_names_absent_from_source(llm_output: str, source_text: str) -> str:
    """Remove names from an analysis that the chapter never mentions.

    The consistency analysis is asked to list the people of *this* chapter, so
    a Chinese name it writes that does not occur in the chapter text was not
    read from the chapter: it is the model echoing the prompt's example pair
    (or a name it made up).  Leaving it in is not harmless — the pair seeds the
    glossary, the glossary is offered back to the model as an established
    character, and every later chapter repeats it.  That is how a name from
    one book ends up in the rules of every other book.
    """
    if not llm_output or not source_text:
        return llm_output
    return strip_names(
        llm_output,
        lambda name: name in PROMPT_TEMPLATE_NAMES
        or (has_cjk(name) and name not in source_text),
    )
def fold_name(name: str) -> str:
    """Diacritic-insensitive comparison key: 'Bạch Thanh Hạ' → 'bach thanh ha'."""
    value = unicodedata.normalize("NFD", name or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.replace("đ", "d").replace("Đ", "D")
    return re.sub(r"\s+", " ", value).strip().lower()
def looks_like_pinyin(name: str) -> bool:
    """True for a 2-3 word Latin string built only from pinyin syllables."""
    value = (name or "").strip()
    if not value or has_cjk(value):
        return False
    tokens = value.split()
    if not 2 <= len(tokens) <= 3:
        return False
    if not all(tok.isascii() and tok.isalpha() for tok in tokens):
        return False
    if not all(tok.lower() in _PINYIN_SYLLABLES for tok in tokens):
        return False
    return all(tok[0].isupper() for tok in tokens)
def _safe_to_rewrite(value: str) -> bool:
    """Is this form shape-safe to replace literally inside a written EPUB?

    Only proper-name-shaped strings qualify: they start with a capital.
    Role labels (``đạo trưởng``, ``học sinh``) and mid-sentence phrases are
    ordinary words — swapping them in place would corrupt prose, so both the
    surface and its canonical must be name-shaped."""
    text = (value or "").strip()
    return bool(text) and text[:1].isupper()
_COMMON_WORDS = frozenset(
    """
    một hai ba bốn năm sáu bảy tám chín mười lăm nửa
    tôi bạn tao mày tớ tụi bọn hắn gã kẻ tên ai người mình
    anh em chị chú thím dì ông bà cô cha mẹ bố vợ chồng con cháu thầy trò
    gặp nói nghe nhìn thấy biết muốn phải được không nhưng hoặc vì là có sẽ
    đang vẫn còn lại vào ra đi đến ở làm cho chơi chờ đứng ngồi nằm nghĩ bảo
    chưa đã vừa rồi nữa thật hẳn rất quá này kia ấy đó vậy thế sao như với
    hay thôi nhé luôn luôn vừa lúc khi cho bởi nếu như ngoài trong trước sau
    nguyễn trần huỳnh phạm đặng trịnh vương hoàng văn dương quốc
    """.split()
)
def _risky_as_surface(surface: str) -> bool:
    """Would literally swapping *surface* into a book rewrite ordinary text?

    ``_safe_to_rewrite`` only checks that the form looks name-shaped
    (capitalised), but a sentence-initial ordinary word looks name-shaped
    too: the glossary entry ``Hải`` carried the pinyin surface ``Hai`` and
    every ``Hai người`` at a sentence start became ``Hải người``.  So a
    single short token (``Hai``, ``Cố``, ``Lạc``), a bare surname
    (``Trần``, ``Nguyễn``) or one built only from common words
    (``Hai Người``) is never rewritten wholesale — it cannot be told apart
    from prose.  Mixed-script garble (``Thẩm梨初``) can only come from
    translated text, and multi-word names are distinctive enough, so both
    stay eligible."""
    value = (surface or "").strip()
    if not value or has_cjk(value):
        return False
    tokens = value.split()
    if len(tokens) == 1 and len(tokens[0]) <= 3:
        return True
    return all(tok.lower() in _COMMON_WORDS for tok in tokens)
def _inside_known_name(surface: str, names) -> bool:
    """Is *surface* part of a name we already know?

    Rewriting it would grow that name into a duplicated one: the surface
    ``Giang`` (pinyin of 江俞) sits inside the canonicals ``Giang Du`` and
    ``Giang Tích``, so ``text.replace`` turned every ``Giang Tích`` into
    ``Giang Du Tích`` and, one pass later, ``Giang Du Du Tích``.  Checking
    every known name — not just the surface's own entry — also catches
    cross-entry hits like ``Meng Meng`` inside canonical
    ``Lưu Meng Meng``."""
    return any(surface in name for name in names if name)
def split_name_pair(part: str) -> tuple[str | None, str]:
    """Split one ``Characters:`` item that carries its source form.

    ``'白清夏=Bạch Thanh Hạ'`` → ``('白清夏', 'Bạch Thanh Hạ')`` (Hán tự)
    ``'Bai Qing Xia=Bạch Thanh Hạ'`` → ``('Bai Qing Xia', ...)`` (pinyin)
    ``'Bạch Thanh Hạ'`` → ``(None, 'Bạch Thanh Hạ')``  (no pair — unchanged)
    """
    value = (part or "").strip()
    if "=" not in value:
        return None, value
    left, right = value.split("=", 1)
    left, right = left.strip(), right.strip()
    if not right:
        return None, left
    if has_cjk(left) and not has_cjk(right):
        return (left or None), right
    if has_cjk(right) and not has_cjk(left):
        return (right or None), left
    # Neither side is Chinese (pinyin=Vietnamese) or both are: the prompt asks
    # for "source=Vietnamese", so keep the right-hand side as the name.
    return (left or None), right
def parse_repair_output(text: str) -> tuple[list[tuple[str, str | None, str]], list[str]]:
    """Parse a name-repair reply.

    ``'Bai Qing Xia -> 白清夏 = Bạch Thanh Hạ'`` → ``('Bai Qing Xia', '白清夏', 'Bạch Thanh Hạ')``
    ``'KEEP: Hải An'`` → kept verbatim.

    Returns ``(mappings, keep)``.
    """
    mappings: list[tuple[str, str | None, str]] = []
    keep: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("-•* ").strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith("keep"):
            value = line.split(":", 1)[-1].strip() if ":" in line else ""
            if value:
                keep.append(value)
            continue
        if "=" not in line:
            continue
        if "->" in line:
            left, right = line.split("->", 1)
            form = left.strip()
            source, vietnamese = (right.split("=", 1) + [""])[:2]
            source, vietnamese = source.strip(), vietnamese.strip()
            # the model sometimes swaps the sides — Chinese belongs on the left
            if has_cjk(vietnamese) and not has_cjk(source):
                source, vietnamese = vietnamese, source
            if not form or not vietnamese or has_cjk(vietnamese):
                continue
            mappings.append((form, source or None, vietnamese))
        else:
            # 'Bai Qing Xia = Bạch Thanh Hạ' — no Chinese recovered
            form, vietnamese = (line.split("=", 1) + [""])[:2]
            form, vietnamese = form.strip(), vietnamese.strip()
            if not form or not vietnamese or has_cjk(vietnamese):
                continue
            mappings.append((form, None, vietnamese))
    return mappings, keep
def _norm_chapter_map(raw) -> dict:
    """JSON turns integer object keys into strings — map them back."""
    out = {}
    for key, value in (raw or {}).items():
        try:
            out[int(key)] = value
        except (TypeError, ValueError):
            continue
    return out
def _strip_numbering(part: str) -> str:
    """``' 1) Bạch Thanh Hạ '`` → ``'Bạch Thanh Hạ'``."""
    name = re.sub(r"^\s*\d\s*\)\s*", "", part).strip().rstrip(":").strip()
    return name.strip("\"'“”")
def _target_in_scope(target: str, scope: set[str]) -> bool:
    """An addressee may be written as ``"A, B"`` — any part counts."""
    if target in scope:
        return True
    return any(part.strip() in scope for part in target.split(","))
RELATIONS_SCHEMA = 2


def _norm_relations(raw, legacy: bool = False, seen_chapter: int = 0) -> dict[str, dict]:
    """Keep one character's relationship map well-formed: ``{other: info}``.

    ``info`` carries the short category ``type`` (bố con, vợ chồng, hàng xóm,
    bạn thân, thanh mai trúc mã, người yêu, đồng nghiệp, …), the free-text
    ``label`` rendered into the prompt, the ``chapter`` the fact was learned in
    and who wrote it (``source`` = ``"analysis"`` or ``"user"``).

    A relationship changes as the story goes on (bạn thân → người yêu → vợ), so
    the two extra fields are what makes an update possible at all: a later
    chapter replaces an analysis-written pair, a hand-written one never loses.
    A bare string value (``{"Thẩm Lê Sơ": "người yêu"}``) is a hand edit —
    that is the normal way to add a relation the analysis never saw.

    ``legacy`` marks a file written before this schema (no ``_relations_schema``
    key): its pairs were written by the analysis, so they are adopted as
    analysis facts and dated with the character's ``last_seen`` chapter instead
    of being frozen as hand edits — otherwise the books already in progress
    would never see a relationship update.
    """
    out: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return out
    for target, info in raw.items():
        target_key = str(target or "").strip()
        if not target_key:
            continue
        hand_written = isinstance(info, str)
        if hand_written:
            info = {"type": info, "label": info}
        if not isinstance(info, dict):
            continue
        rel_type = str(info.get("type") or "").strip()
        label = str(info.get("label") or "").strip()
        if not rel_type and label:
            # "người yêu: xưng anh/em" → type "người yêu"
            rel_type = label.split(":", 1)[0].strip()
        if not rel_type and not label:
            continue
        # Anything that does not say it came from the analysis is treated as a
        # hand edit: a pair the user wrote must never be overwritten by the next
        # chapter, and only this code writes ``source: analysis``.
        source = str(info.get("source") or "").strip().lower()
        if source not in ("analysis", "user"):
            # A bare string is only ever written by a human; a dict without a
            # source came from the analysis in a legacy file, or from a human
            # in a file this code wrote.
            if hand_written:
                source = "user"
            else:
                source = "analysis" if legacy else "user"
        try:
            chapter = int(info.get("chapter") or 0)
        except (TypeError, ValueError):
            chapter = 0
        if not chapter and legacy and source == "analysis":
            chapter = int(seen_chapter or 0)
        out[target_key] = {
            "type": rel_type,
            "label": label,
            "chapter": max(0, chapter),
            "source": source,
        }
    return out
def _relation_text(info: dict) -> str:
    """Render one relation for the prompt without repeating the category.

    ``type="người yêu", label="xưng anh/em"`` → ``"người yêu: xưng anh/em"``;
    a label that already carries the category (or is the only value) is
    printed verbatim.
    """
    rel_type = str((info or {}).get("type") or "").strip()
    label = str((info or {}).get("label") or "").strip()
    if not label:
        return rel_type
    if not rel_type or label == rel_type or label.startswith(rel_type):
        return label
    return f"{rel_type}: {label}"
@dataclass
class CharacterEntry:
    """A single character's addressing + relationship profile."""
    names: list[str] = field(default_factory=list)       # aliases / names used in text
    calls: dict[str, str] = field(default_factory=dict)  # {target_name: "xung hô"}
    pronouns: dict[str, str] = field(default_factory=dict)  # {context: "pronoun"}
    # Quan hệ với nhân vật khác — {other_name: {"type", "label"}} where "type"
    # is a short category (bố con, vợ chồng, hàng xóm, bạn thân, thanh mai
    # trúc mã, người yêu, đồng nghiệp, sư phụ - đồ đệ, …) and "label" the
    # free-text detail.  Lives next to ``calls`` on purpose: the relationship
    # ("hai người là người yêu") and the xưng hô derived from it are separate
    # facts and are edited independently.
    relations: dict[str, dict[str, str]] = field(default_factory=dict)
    notes: str = ""
    last_seen: int = 0   # chapter that last mentioned this character (recency)
def prune_names(data: dict, names: set[str]) -> dict:
    """Remove *names* (Chinese or Vietnamese) from a rules-file dictionary.

    Works on the JSON shape (``characters`` / ``name_glossary`` /
    ``_chapter_analyses`` / ``_pending_names`` / ``name_whitelist``) so the same
    code can heal a file on load and be driven by ``tools/qa/
    strip_foreign_names.py``.  Returns a report of what was dropped.

    A name is removed from the glossary (which is what feeds the prompt), from
    every character entry and every pointer at it (``names``, ``calls``,
    ``relations``), and from the stored analyses, where it also widens the
    per-chapter scope.
    """
    report = {
        "glossary": 0,
        "characters": 0,
        "reference": 0,
        "analyses": 0,
        "pending": 0,
        "whitelist": 0,
    }
    if not data:
        return report

    def mentions(text) -> bool:
        text = str(text or "")
        return any(name in text for name in names)

    removed_vn: set[str] = set()

    def is_foreign(surface: str) -> bool:
        return surface in names or surface in removed_vn

    # 1. Glossary entries that exist to spell one of these names.
    kept_glossary = []
    for entry in data.get("name_glossary") or []:
        if not isinstance(entry, dict):
            continue
        if any(mentions(v) for v in entry.get("cn") or []):
            canonical = str(entry.get("canonical") or "").strip()
            if canonical:
                removed_vn.add(canonical)
            report["glossary"] += 1
            continue
        variants = [str(v) for v in entry.get("variants") or []]
        if any(mentions(v) for v in variants):
            entry = dict(entry)
            entry["variants"] = [v for v in variants if not mentions(v)]
            report["reference"] += 1
        kept_glossary.append(entry)
    data["name_glossary"] = kept_glossary

    # 2. Character entries of those names, and every pointer at them.
    characters = data.get("characters") or {}
    for vn in removed_vn:
        if vn in characters:
            del characters[vn]
            report["characters"] += 1
    for entry in characters.values():
        if not isinstance(entry, dict):
            continue
        names_list = [n for n in entry.get("names") or [] if not is_foreign(n)]
        if len(names_list) != len(entry.get("names") or []):
            entry["names"] = names_list
            report["reference"] += 1
        for key in ("calls", "relations", "pronouns"):
            bucket = entry.get(key) or {}
            if not isinstance(bucket, dict):
                continue
            for pointer in [p for p in bucket if is_foreign(p) or mentions(p)]:
                del bucket[pointer]
                report["reference"] += 1
    data["characters"] = {
        owner: entry
        for owner, entry in characters.items()
        if not is_foreign(owner) and not mentions(owner)
    }

    # 3. Stored analyses: drop the pair, or the line naming such a character.
    analyses = data.get("_chapter_analyses") or {}
    for chapter, text in list(analyses.items()):
        cleaned = strip_names(str(text), is_foreign)
        if cleaned == text:
            continue
        report["analyses"] += 1
        if cleaned.strip():
            analyses[chapter] = cleaned
        else:
            del analyses[chapter]
    if analyses:
        data["_chapter_analyses"] = analyses

    # 4. Pending names and the whitelist never need them either.
    pending = data.get("_pending_names") or {}
    for key in [k for k in pending if is_foreign(k) or mentions(k)]:
        del pending[key]
        report["pending"] += 1
    data["_pending_names"] = pending

    whitelist = [
        w
        for w in data.get("name_whitelist") or []
        if not is_foreign(str(w)) and not mentions(w)
    ]
    report["whitelist"] = len(data.get("name_whitelist") or []) - len(whitelist)
    data["name_whitelist"] = whitelist
    return report
def _norm_glossary(raw) -> list[dict]:
    """Keep glossary groups well-formed: one canonical + string lists."""
    out: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        canonical = str(item.get("canonical") or "").strip()
        if not canonical:
            continue
        out.append(
            {
                "canonical": canonical,
                "variants": [str(v).strip() for v in item.get("variants", []) if str(v).strip()],
                "cn": [str(v).strip() for v in item.get("cn", []) if str(v).strip()],
                "pinyin": [str(v).strip() for v in item.get("pinyin", []) if str(v).strip()],
            }
        )
    return out
@dataclass
class GlobalRulesState:
    """Full state of the global rules for a translation job."""
    characters: dict[str, CharacterEntry] = field(default_factory=dict)
    narration_defaults: dict[str, str] = field(default_factory=dict)
    fallback: str = ""
    version: int = 1
    updated_at: str = ""
    # Canonical-name glossary (user-editable, job preserves manual edits):
    # [{"canonical": "Bạch Thanh Hạ", "variants": [...], "cn": [...],
    #   "pinyin": [...]}] — the single source of truth for how a person is
    # spelled, used to canonicalise analyses and to block pinyin in output.
    name_glossary: list[dict] = field(default_factory=list)
    # Forms the user marked "this is not pinyin / keep as-is" — never flagged.
    name_whitelist: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "characters": {
                name: asdict(entry) for name, entry in self.characters.items()
            },
            "narration_defaults": self.narration_defaults,
            "fallback": self.fallback,
            "version": self.version,
            "updated_at": self.updated_at,
            "name_glossary": self.name_glossary,
            "name_whitelist": self.name_whitelist,
            "_relations_schema": RELATIONS_SCHEMA,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GlobalRulesState":
        chars = {}
        legacy = d.get("_relations_schema") != RELATIONS_SCHEMA
        for name, entry_d in d.get("characters", {}).items():
            last_seen = int(entry_d.get("last_seen", 0) or 0)
            chars[name] = CharacterEntry(
                names=entry_d.get("names", []),
                calls=entry_d.get("calls", {}),
                pronouns=entry_d.get("pronouns", {}),
                relations=_norm_relations(
                    entry_d.get("relations"), legacy=legacy, seen_chapter=last_seen
                ),
                notes=entry_d.get("notes", ""),
                last_seen=last_seen,
            )
        return cls(
            characters=chars,
            narration_defaults=d.get("narration_defaults", {}),
            fallback=d.get("fallback", ""),
            version=d.get("version", 1),
            updated_at=d.get("updated_at", ""),
            name_glossary=_norm_glossary(d.get("name_glossary")),
            name_whitelist=[
                str(v).strip() for v in d.get("name_whitelist", []) if str(v).strip()
            ],
        )
