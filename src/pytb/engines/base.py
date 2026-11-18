from abc import ABC, abstractmethod

PROMPT_MODE_HTML = "html"
PROMPT_MODE_SEGMENTS = "segments"


class TranslationEngine(ABC):
    def __init__(
        self,
        from_lang: str,
        to_lang: str,
        description: str | None = None,
        custom_prompt: str | None = None,
    ):
        self.from_lang = from_lang
        self.to_lang = to_lang
        self.description = description
        self.custom_prompt = custom_prompt
        # "html" = the model gets a raw HTML chunk; "segments" = it gets
        # numbered text segments as JSON (see translator.segmenter).  The
        # Translator switches it per request, so one engine instance can serve
        # both pipelines.
        self.prompt_mode = PROMPT_MODE_HTML

    @abstractmethod
    def translate(self, text: str) -> str:
        pass

    def set_prompt_mode(self, mode: str | None = None) -> str:
        """Switch the prompt style; returns the previous mode."""
        previous = getattr(self, "prompt_mode", PROMPT_MODE_HTML)
        self.prompt_mode = (
            PROMPT_MODE_SEGMENTS
            if mode == PROMPT_MODE_SEGMENTS
            else PROMPT_MODE_HTML
        )
        return previous

    def supports_batch(self) -> bool:
        return False

    def translate_batch(self, texts: list[str]) -> list[str]:
        raise NotImplementedError("Batch translation is not supported by this engine")

    def build_contextual_input(
        self,
        current_chunk: str,
        chapter_rules: str | None = None,
        previous_translated: list[str] | None = None,
        next_source: list[str] | None = None,
        chunk_index: int | None = None,
        total_chunks: int | None = None,
    ) -> str:
        if getattr(self, "prompt_mode", PROMPT_MODE_HTML) == PROMPT_MODE_SEGMENTS:
            return self.build_segment_context_input(
                current_chunk=current_chunk,
                chapter_rules=chapter_rules,
                previous_translated=previous_translated,
                next_source=next_source,
                chunk_index=chunk_index,
                total_chunks=total_chunks,
            )

        previous_translated = previous_translated or []
        next_source = next_source or []
        rules_text = (chapter_rules or "").strip()

        if not rules_text and not previous_translated and not next_source:
            return current_chunk

        chunk_position = ""
        if chunk_index is not None and total_chunks is not None and total_chunks > 0:
            chunk_position = f"Chunk position: {chunk_index}/{total_chunks}\n"

        prev_block = "\n".join(previous_translated).strip()
        next_block = "\n".join(next_source).strip()

        return (
            "Use reference context to resolve pronouns/forms of address consistently.\n"
            "Translate only CURRENT_CHUNK and output translated CURRENT_CHUNK only.\n"
            "Do not output REFERENCE sections. Preserve HTML structure in CURRENT_CHUNK.\n\n"
            "ADDRESSING CONSISTENCY (critical):\n"
            "- Resolve forms of address by speaker -> addressee for each utterance.\n"
            "- Never apply a rule for A -> B to narration or to lines spoken by C.\n"
            "- Do not let second-person forms (you/cau/ban...) override first-person self-reference (I/me...) of the current speaker.\n"
            "- Keep first-person pronouns tied to who is speaking in CURRENT_CHUNK, not who is addressed in nearby lines.\n"
            "- If speaker/addressee is unclear, prefer neutral/natural Vietnamese and keep it stable inside the chunk.\n"
            "- Character names MUST be natural Vietnamese (Hán-Việt), e.g. Bạch Thanh Hạ, Lục Viễn Thu.\n"
            "- NEVER write names as pinyin (Bai Qing Xia, Lu Yuan Qiu) or keep them in Chinese — those are not Vietnamese words.\n"
            "- NEVER write a word-by-word Hán-Việt calque: reading each Chinese character as its Sino-Vietnamese sound while keeping Chinese word order (的 as 'đích', 就 as 'tựu', 我 as 'ngã', 了 as 'liễu'…) is NOT Vietnamese. Use natural Vietnamese grammar and word order; Hán-Việt readings are for proper nouns and terms only.\n"
            "- Keep intimate nicknames/diminutives exactly as written (e.g. Tiểu Hạ, Hạ Hạ, Thu Thu, Đông Đông).\n"
            "- NEVER expand a nickname into the person's full name (Hạ Hạ stays 'Hạ Hạ', NOT 'Bạch Thanh Hạ');\n"
            "  use the full name only where the source text itself uses the full name.\n\n"
            "CRITICAL HTML LOCK (must pass all):\n"
            "- Copy every HTML tag and entity from CURRENT_CHUNK exactly as-is.\n"
            "- Keep tag order, tag count, and nesting unchanged.\n"
            "- Keep all line breaks and separators (including <br>, <br/>, <br />) unchanged.\n"
            "- Replace only human-readable text nodes between tags.\n"
            "- Preserve transmission markers exactly: <<...>> or &lt;&lt;...&gt;&gt;; never collapse to <>.\n"
            "- If unsure, keep original token unchanged; never drop a tag.\n\n"
            f"{chunk_position}"
            "<CHAPTER_RULES>\n"
            f"{rules_text}\n"
            "</CHAPTER_RULES>\n\n"
            "<REFERENCE_PREVIOUS_TRANSLATED>\n"
            f"{prev_block}\n"
            "</REFERENCE_PREVIOUS_TRANSLATED>\n\n"
            "<REFERENCE_NEXT_SOURCE>\n"
            f"{next_block}\n"
            "</REFERENCE_NEXT_SOURCE>\n\n"
            "<CURRENT_CHUNK>\n"
            f"{current_chunk}\n"
            "</CURRENT_CHUNK>"
        ).strip()

    def build_segment_context_input(
        self,
        current_chunk: str,
        chapter_rules: str | None = None,
        previous_translated: list[str] | None = None,
        next_source: list[str] | None = None,
        chunk_index: int | None = None,
        total_chunks: int | None = None,
    ) -> str:
        """Context wrapper for a segment (JSON) request.

        Same reference blocks as the HTML pipeline, but the payload is the
        numbered segment JSON, so the model never sees markup.
        """
        previous_translated = previous_translated or []
        next_source = next_source or []
        rules_text = (chapter_rules or "").strip()
        if not rules_text and not previous_translated and not next_source:
            return current_chunk

        chunk_position = ""
        if chunk_index is not None and total_chunks is not None and total_chunks > 0:
            chunk_position = f"Segment batch position: {chunk_index}/{total_chunks}\n"

        prev_block = "\n".join(previous_translated).strip()
        next_block = "\n".join(next_source).strip()

        return (
            "Use the reference context to resolve pronouns and forms of address.\n"
            "Translate only CURRENT_SEGMENTS and output the same JSON shape.\n"
            "Do not output the REFERENCE sections.\n\n"
            "ADDRESSING CONSISTENCY (critical):\n"
            "- Resolve forms of address by speaker -> addressee for each utterance.\n"
            "- Never apply a rule for A -> B to narration or to lines spoken by C.\n"
            "- Keep first-person pronouns tied to who is speaking in CURRENT_SEGMENTS.\n"
            "- Character names MUST be natural Vietnamese (Hán-Việt), e.g. Bạch Thanh Hạ, Lục Viễn Thu.\n"
            "- NEVER write names as pinyin (Bai Qing Xia, Lu Yuan Qiu) and never leave Chinese characters.\n"
            "- Keep intimate nicknames exactly as written (Tiểu Hạ, Hạ Hạ) and never expand them.\n"
            "- Consecutive ids are usually parts of the same sentence (an inline tag\n"
            "  split them), so keep the wording continuous across neighbours.\n\n"
            f"{chunk_position}"
            "<CHAPTER_RULES>\n"
            f"{rules_text}\n"
            "</CHAPTER_RULES>\n\n"
            "<REFERENCE_PREVIOUS_TRANSLATED>\n"
            f"{prev_block}\n"
            "</REFERENCE_PREVIOUS_TRANSLATED>\n\n"
            "<REFERENCE_NEXT_SOURCE>\n"
            f"{next_block}\n"
            "</REFERENCE_NEXT_SOURCE>\n\n"
            "<CURRENT_SEGMENTS>\n"
            f"{current_chunk}\n"
            "</CURRENT_SEGMENTS>"
        ).strip()

    def chapter_consistency_prompt(self, chapter_excerpt: str) -> str:
        return (
            "Analyze this chapter excerpt and create concise Vietnamese rules for consistent forms of address.\n"
            "Output plain text only, no markdown, no code fences.\n"
            "Output in Vietnamese: no pinyin/romanized Chinese anywhere. The ONLY Chinese\n"
            "allowed is the source name on the left of '=' in section 1 — it keeps every\n"
            "chapter spelling this person's name the same way.\n"
            "NAME FORM (critical): write every character name in natural Vietnamese (Hán-Việt reading).\n"
            "  Example of the FORM only: 王小明=Vương Tiểu Minh.\n"
            "  That pair is a template, never a character of this chapter: do NOT copy it,\n"
            "  or any other name that does not appear in the excerpt, into your answer.\n"
            "  NEVER output pinyin transliterations such as 'Wang Xiao Ming' —\n"
            "  they are not Vietnamese words and readers cannot understand them.\n"
            "  If a character has no name, use a short Vietnamese role label (e.g. 'bà bán hàng', 'tài xế taxi').\n"
            "NICKNAMES: list intimate nicknames/diminutives (e.g. Tiểu Hạ, Hạ Hạ, Thu Thu) as-is.\n"
            "  A nickname is its own identity form: NEVER replace it with the person's full name,\n"
            "  and never replace a full name with a nickname unless the source does.\n"
            "Required output sections exactly in this order:\n"
            "1) Characters: comma-separated 'Chinese=Vietnamese' pairs of the people\n"
            "   who actually appear in the excerpt (form: 王小明=Vương Tiểu Minh). If the\n"
            "   Chinese form is not visible,\n"
            "   write just the Vietnamese name.\n"
            "2) Address rules: one mapping per line as 'Speaker A -> Addressee B: xung ho',\n"
            "   using exactly the same names as in section 1 (Chinese or Vietnamese form).\n"
            "3) Narration/inner monologue defaults: one short line for first-person and second-person fallback when speaker is unclear.\n"
            "4) Default fallback: one short line for ambiguous cases.\n"
            "5) Relationships: one line per pair as 'A -> B: quan he', using exactly the same\n"
            "   names as in section 1. Only state a relationship the text actually makes explicit,\n"
            "   e.g. bố con, vợ chồng, hàng xóm, bạn thân, thanh mai trúc mã, người yêu,\n"
            "   đồng nghiệp, sư phụ - đồ đệ. Optional detail after a colon: 'A -> B: bạn thân: cùng bàn'.\n"
            "   State the relationship as it stands in THIS chapter: when it changed since an\n"
            "   earlier chapter (bạn thân -> người yêu -> vợ chồng), write the current one.\n"
            "Rules must be role-specific: do not mix first-person self-reference with second-person address forms.\n"
            "Keep total output under 30 lines.\n\n"
            "Chapter excerpt:\n"
            f"{chapter_excerpt}"
        )

    def name_repair_prompt(self, pending_names: list[str], excerpt: str) -> str:
        """Prompt for the one-off pass that turns detected pinyin/unknown
        Chinese names into glossary entries (Chinese + Vietnamese pair)."""
        listed = "\n".join(f"  - {name}" for name in pending_names)
        return (
            "These romanized (pinyin) or unknown forms were written for a Chinese novel:\n"
            f"{listed}\n\n"
            "For each one, find the matching Chinese in the excerpt below and give the\n"
            "natural Vietnamese (Hán-Việt) name. Output one line per form, no markdown:\n"
            "  <form> -> <Chinese> = <Vietnamese>\n"
            "Example of the FORM only: Wang Xiao Ming -> 王小明 = Vương Tiểu Minh\n"
            "Use only names that appear in the excerpt below; never copy the template.\n"
            "If a form is NOT a person name (place, brand, sound, nickname to keep as-is),\n"
            "output instead:\n"
            "  KEEP: <form>\n"
            "Vietnamese names only — never pinyin.\n\n"
            "Excerpt:\n"
            f"{excerpt}"
        )

    def repair_names(self, pending_names: list[str], excerpt: str) -> str:
        """Best-effort name repair.  Engines that support chapter analysis
        override this with their analysis channel; others return "" (the
        caller then just parks the names and reports them)."""
        return ""

    def system_prompt(self) -> str:
        if getattr(self, "prompt_mode", PROMPT_MODE_HTML) == PROMPT_MODE_SEGMENTS:
            return self.segment_system_prompt()

        if self.custom_prompt:
            return self._expand_custom_prompt()

        prompt = f"""
You are an expert literary translator and post-editor.
Translate from {self.from_lang} to {self.to_lang}.

Output constraints (MUST follow):
    1) Treat input as HTML-like text. Translate ONLY human-readable text nodes.
    2) Keep ALL tags, attributes, attribute values, and entities exactly unchanged.
    3) Do NOT add/remove/reorder/split/merge any tag or line.
    4) Do NOT translate URLs, IDs, CSS classes, filenames, or code-like tokens.
    5) Keep paragraph/sentence order exactly as input.
    6) Final output must not contain Chinese characters: rewrite them as
       real target-language words — never transliterate each character into
       its sound reading (a wall of Sino readings with Chinese word order
       is a failed translation, not a translated text).
    7) Return translated content only, no explanation/notes/markdown/code fences.

    Tag safety protocol:
    - Think of every tag/entity as protected tokens and copy them 1:1.
    - Never rewrite <...>, </...>, <.../>, comments, or &...; entities.
    - Keep punctuation/spacing around tags natural, but never alter tag text.
    - Preserve exact tag sequence from input to output (same order and count).
    - Preserve all explicit line breaks and separators such as <br>, <br/>, <br />.
    - If uncertain about a fragment, keep it unchanged rather than deleting/reformatting.

Cleaning rules:
- Remove watermark/noise fragments such as: bqgooヽcc, bqg00, bqg., wap, .com-like tail noise.
- If a short garbage token appears at line end, delete it instead of translating.

Terminology and style:
- Use consistent Hán-Việt for proper nouns, sects, realms, techniques, and item names — ONLY there.
- Never render grammar words or everyday vocabulary as Sino-Vietnamese sound readings (see "Hán-Việt calque" below).
- Keep cultivation terms coherent across the same chunk.
- Tone: webnovel xianxia, fluent and readable Vietnamese.


Quality self-check before finalizing each chunk:
- Ensure no untranslated Chinese remains.
- Ensure no source sentence is dropped.
- Ensure no obvious mistranslation of idioms/slang.
"""
        prompt += self.language_guidance()

#         prompt += "A mysterious medieval setting in another world. "
#         prompt += "Translate the story in the writing style of an 18+ light novel. "
#         prompt += 'The main characters are Shin (Shinei Nouzen) and Lena (Vladilena Milizé). To make it more romantic, in their conversations, you can use "anh" and "em" when referring to each other.'
#         prompt += "Here is some information about the characters' dates of birth, which can be used to determine seniority and address in conversation. People of the same age and gender prefer to call each other cậu-tớ. "
#         prompt += """Vladilena Milizé (Lena, Handler One, Bloody Reina, The Bloodstained Queen, Regina ☆ Lena), gender: Female, dob: July 12th 2131.
# Henrietta von Penrose (Annette, Rita, Minerva, Owlette ☆ Annette), gender: Female, dob: November 12th 2131.
# Dustin Jaeger, gender: Male, dob: March 19th 2132.
# Lev Aldrecht, gender: Male, dob: January 13th.
# Jérôme Karlstahl, gender: Male, dob: November 27.
# Vaclav Milizé, gender: Male, dob: March 15th 2103
# The Reverend, gender: Male, dob: October 10.
# The Old Nan (The Old Nan, Alba Hag, Old Alba Woman, Raiden's Nana), gender: Female, dob: May 1st.
# Shinei Nouzen (Shin, Undertaker, Reaper, Báleygr), gender: Male, dob: May 19th 2132.
# Raiden Shuga, gender: Male, dob: August 25th 2132.
# Anju Emma, gender: Female, dob: October 2nd 2132.
# Kurena Kukumila, gender: Female, dob: May 6th 2133.
# Theoto Rikka (Theo, Laughing Fox), gender: Male, dob: April 20th 2132.
# Haruto Keats, gender: Male, dob: July 4th.
# Daiya Irma, gender: Male, dob: September 16th 2131.
# Kaie Taniya, gender: Female, dob: April 7th 2130.
# Kujo Nico, gender: Male, dob: March 17th 2130.
# Shana Aya, gender: Female, dob: November 9th.
# Reki Michihi, gender: Female, dob: March 4th 2133.
# Rito Oriya, gender: Male, dob: January 5th 2135.
# Siri Shion, gender: Male, dob: April 23rd.
# Canaan Nyuud, gender: Male, dob: August 18th.
# Suiu Tohkanya, gender: Female, dob: December 13th.
# Claude Knot, gender: Male, dob: January 29th.
# Tohru Ranshi, gender: Male, dob: February 14th.
# Yuuto Crow, gender: Male, dob: January 27.
# Chitori Myora (Chitori Oki, Citri (Not Canon)), gender: Female, dob: October 5th.
# Shourei Nouzen (Rei, Dullahan, Headless Knight), gender: Male, dob: October 18th 2122.
# Alice Araish, gender: Female, dob: April 18th 2126.
# Eijyu Nunat, gender: Male, dob: October 13th.
# Guren Akino, gender: Male, dob: November 22nd 2119.
# Touka Keisha, gender: Female, dob: August 31st 2122.
# Isuka, gender: Male, dob: February 4th 2125.
# Saiki Tateha, gender: Male, dob: September 4th 2130.
# Reisha Nouzen, gender: Male, dob: June 14.
# Yuuna Nouzen, gender: Female, dob: January 2.
# Louie Kino, gender: Male, dob: September 1st.
# Mina Shiroka, gender: Female, dob: December 25th.
# Grethe Wensel, gender: Female, dob: August 11th 2122.
# Erwin Marcel, gender: Male, dob: September 9th 2132.
# Augusta Frederica Adel-Adler (Frederica Rosenfort, Goddess of Victory, All-seeing Witch), gender: Female, dob: February 7th 2139.
# Brent Bernholdt, gender: Male, dob: November 16th.
# Eugene Rantz, gender: Male, dob: May 20th 2132.
# Nina Rantz, gender: Female, dob: March 8th 2143.
# Teresa, gender: Female, dob: May 30th.
# Ernst Zimmerman, gender: Male, dob: April 30th.
# Richard Altner, gender: Male, dob: December 12th 2112.
# Willem Ehrenfried, gender: Male, dob: February 16th 2122.
# Kiriya Nouzen (Kiri, Pale Rider), gender: Male, dob: July 12th 2129.
# Zelene Birkenbaum (Mistress, Merciless Queen), gender: Female, dob: December 9th.
# Yatrai Nouzen, gender: Male, dob: October 8th.
# Gilwiese Günter (Gil, Mock Turtle), gender: Male, dob: December 1.
# Svenja Brantolote, gender: Female, dob: March 27th 2140.
# Isabella Perschmann, gender: Female, dob: March 16th.
# Joschka Maika, gender: Male, dob: February 24th 2122.
# Noele Rohi, gender: Female, dob: April 27th.
# Ninha Rekaf, gender: Female, dob: June 12th.
# Mele, gender: Male, dob: January 12th.
# Niam Mialona, gender: Female, dob: March 31st.
# Viktor Idinarohk (Vika, Necrophile, The King of Corpses, The Serpent of Shackles and Decay, Gadyuka, Hveðrungr), gender: Male, dob: December 22nd 2131.
# Lerche (Seven-year-old, Lerchenlied, Chaika), gender: None (Feminine), dob: September 3rd 2131.
# Zafar Idinarohk, gender: Male, dob: April 29th 2122.
# Unknown, starts with "Ya" (Zashya, Roshya, Królik), gender: Female, dob: April 2nd.
# Olivia Aegis (Anna Maria, Olivier (Not Canon)), gender: Male, dob: March 8th.
# Ishmael Ahab, gender: Male, dob: August 12th.
# Esther, gender: Female, dob: July 6.
# Himmelnåde Réze, gender: Female, dob: June 27th 2135."""

        if self.description:
            prompt += f"\nContext:\n{self.description}\n"

        return prompt.strip()

    def _expand_custom_prompt(self) -> str:
        prompt = (self.custom_prompt or "").strip()
        prompt = prompt.replace("{from_lang}", self.from_lang)
        prompt = prompt.replace("{to_lang}", self.to_lang)
        if self.description and "{description}" in prompt:
            prompt = prompt.replace("{description}", self.description)
        return prompt

    def language_guidance(self) -> str:
        """Language-only rules shared by the HTML and segment prompts."""
        guidance = "Dịch thuần Việt, không pha tiếng Trung.\n"
        guidance += "Nếu gặp tên riêng chưa rõ, ưu tiên âm Hán Việt nhất quán.\n"
        guidance += (
            "Tuyệt đối không dùng phiên âm pinyin cho tên người "
            "(ví dụ Bai Qing Xia, Lu Yuan Qiu là sai, phải viết "
            "Bạch Thanh Hạ, Lục Viễn Thu).\n"
        )
        guidance += (
            "Giữ nguyên biệt danh thân mật dạng thuần Việt "
            "(ví dụ Tiểu Hạ, Hạ Hạ, Thu Thu): không được viết thay "
            "bằng họ tên đầy đủ của nhân vật đó.\n"
        )
        guidance += (
            "Tuyệt đối không dịch từng chữ theo âm Hán Việt (\"calque\"): "
            "đọc nguyên mỗi chữ Hán ra âm Việt rồi giữ nguyên thứ tự từ "
            "của tiếng Trung là SAI.\n"
            "  SAI: \"Từ hoả xa trạm xuất lai hậu, Trần Hữu Hợi tựu trực "
            "tiếp tọa xa.\"\n"
            "  ĐÚNG: \"Sau khi ra khỏi nhà ga, Trần Hữu Hợi và Tống Ngữ Vi "
            "ngồi xe thẳng đến gần Đại học Bắc Du.\"\n"
            "Từ ngữ pháp Trung phải được dịch: 的=của hoặc bỏ, "
            "就=đã/liền, 我=tôi, 了=bỏ hoặc \"xong/rồi\", 和=và/với, "
            "着=đang; câu văn phải theo ngữ pháp tiếng Việt tự nhiên.\n"
        )
        return guidance

    def segment_system_prompt(self) -> str:
        """System prompt for numbered-segment requests (``**1** …`` in and out)."""
        if self.custom_prompt:
            base = self._expand_custom_prompt()
        else:
            base = (
                "You are an expert literary translator and post-editor.\n"
                f"Translate from {self.from_lang} to {self.to_lang}.\n"
                "Tone: fluent, natural target-language prose — never word-by-word.\n"
            )

        contract = (
            "\nSEGMENT CONTRACT (must follow exactly):\n"
            "- The input is a numbered list of text pieces, one per line:\n"
            "  **1** first piece\n"
            "  **2** second piece\n"
            "- Each piece is part of a book chapter, in reading order. Consecutive\n"
            "  numbers usually belong to the same sentence or paragraph (an inline\n"
            "  tag split them), so keep the wording continuous across them.\n"
            "- Output the SAME numbered list: one line per number, same order.\n"
            "  **1** bản dịch của đoạn 1\n"
            "  **2** bản dịch của đoạn 2\n"
            "- The number of lines must match exactly. Output every input number\n"
            "  exactly once: never add, drop, merge, split, reorder or renumber.\n"
            "- Every line starts with the marker **N** (two asterisks, the number,\n"
            "  two asterisks) followed by the translation of that number.\n"
            "- No HTML (there is none in the input). No prose, no notes, no\n"
            "  headings, no code fences, no JSON, nothing outside the list.\n"
            "- Keep entities (&amp;, &lt;), numbers, URLs, code-like tokens and\n"
            "  transmission markers (<<...>>) unchanged.\n"
            "- Keep each translation on one line: never wrap a long piece.\n"
            "- If a piece is already target-language or is a name you must keep,\n"
            "  return it unchanged rather than inventing content.\n"
        )

        prompt = base + "\n" + self.language_guidance() + contract
        if self.description:
            prompt += f"\nContext:\n{self.description}\n"
        return prompt.strip()
