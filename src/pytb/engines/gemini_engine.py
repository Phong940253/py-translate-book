import google.generativeai as genai
from google.api_core.exceptions import GoogleAPIError
from google.generativeai.types import HarmCategory, HarmBlockThreshold
from .base import TranslationEngine
from ..logging_utils import log_text

DEFAULT_MAX_OUTPUT_TOKENS = 8000
DEFAULT_TEMPERATURE = 0.1
DEFAULT_ANALYSIS_MAX_OUTPUT_TOKENS = 1200


class GeminiEngine(TranslationEngine):
    def __init__(
        self,
        api_key: str,
        model: str | None = None,
        analysis_model: str | None = None,
        **kwargs,
    ):
        super().__init__(**kwargs)

        genai.configure(api_key=api_key)

        self.model_name = model or "gemini-flash-lite"
        self.analysis_model_name = analysis_model or self.model_name
        # The SDK fixes the system prompt when the model object is built, and
        # the translator switches prompt mode per request: one object per prompt.
        self._models: dict[str, genai.GenerativeModel] = {}
        self.analysis_model = genai.GenerativeModel(self.analysis_model_name)

        self.safety = {
            HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT: HarmBlockThreshold.BLOCK_NONE,
            HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT: HarmBlockThreshold.BLOCK_NONE,
            HarmCategory.HARM_CATEGORY_HATE_SPEECH: HarmBlockThreshold.BLOCK_NONE,
            HarmCategory.HARM_CATEGORY_HARASSMENT: HarmBlockThreshold.BLOCK_NONE,
        }

    def _model_for_prompt(self, system_prompt: str) -> genai.GenerativeModel:
        """The translation model carrying ``system_prompt``."""
        if system_prompt not in self._models:
            self._models[system_prompt] = genai.GenerativeModel(
                self.model_name,
                system_instruction=system_prompt,
            )
        return self._models[system_prompt]

    def _generate(self, model, prompt: str, temperature: float, max_tokens: int) -> str:
        """One request -> stripped text; every SDK failure is a RuntimeError,
        which is what the translator retries."""
        try:
            response = model.generate_content(
                prompt,
                generation_config={
                    "temperature": temperature,
                    "max_output_tokens": max_tokens,
                },
                safety_settings=self.safety,
            )
            # ``.text`` raises ValueError on a blocked or empty candidate.
            return (response.text or "").strip()
        except (GoogleAPIError, ValueError) as error:
            raise RuntimeError(f"Gemini request failed: {error}") from error

    def translate(self, text: str) -> str:
        system_prompt = self.system_prompt()
        log_text("GEMINI_SYSTEM_PROMPT", system_prompt)
        log_text("GEMINI_INPUT", text)

        output = self._generate(
            self._model_for_prompt(system_prompt), text, DEFAULT_TEMPERATURE, DEFAULT_MAX_OUTPUT_TOKENS
        )
        if not output:
            raise RuntimeError("Empty Gemini response")

        log_text("GEMINI_OUTPUT", output)
        return output

    def translate_with_context(
        self,
        text: str,
        chapter_rules: str,
        previous_translated: list[str],
        next_source: list[str],
        chunk_index: int | None,
        total_chunks: int | None,
    ) -> str:
        contextual_input = self.build_contextual_input(
            current_chunk=text,
            chapter_rules=chapter_rules,
            previous_translated=previous_translated,
            next_source=next_source,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
        )
        return self.translate(contextual_input)

    def analyze_chapter_consistency(self, chapter_excerpt: str) -> str:
        analysis_prompt = self.chapter_consistency_prompt(chapter_excerpt)
        log_text("GEMINI_CONSISTENCY_ANALYSIS_INPUT", analysis_prompt)

        output = self._generate(
            self.analysis_model, analysis_prompt, 0.2, DEFAULT_ANALYSIS_MAX_OUTPUT_TOKENS
        )
        if not output:
            raise RuntimeError("Empty Gemini consistency analysis response")

        log_text("GEMINI_CONSISTENCY_ANALYSIS_OUTPUT", output)
        return output

    def repair_names(self, pending_names: list[str], excerpt: str) -> str:
        """Turn pinyin/unknown names into Chinese=Vietnamese glossary pairs."""
        if not pending_names:
            return ""
        prompt = self.name_repair_prompt(pending_names, excerpt)
        log_text("GEMINI_NAME_REPAIR_INPUT", prompt)

        output = self._generate(
            self.analysis_model, prompt, 0.1, DEFAULT_ANALYSIS_MAX_OUTPUT_TOKENS
        )
        log_text("GEMINI_NAME_REPAIR_OUTPUT", output)
        return output
