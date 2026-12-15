"""Claude 를 LangChain 채팅 모델 모양으로 — 공식 anthropic SDK 로 부릅니다 (llm.py 의 엔진 'claude').

에이전트 코드가 쓰는 두 가지만 지원합니다:
    (prompt | llm).invoke(...)                                        → 글 (AIMessage)
    (prompt | llm.with_structured_output(스키마, method=...)).invoke(...) → Pydantic 객체 (구조화 출력)

Claude API 쪽에서 정한 것 (2026-10 기준, claude-api 안내):
  - 기본 모델 claude-opus-5-5. effort 는 output_config.effort 로 (기본 medium). temperature 는 보내지 않음 (400 오류)
  - 구조화 출력은 client.beta.messages.parse(output_format=스키마) — SDK 가 스키마를 맞춰 바꾸고 결과를 검증
  - 안전 분류기가 거절하면 서버가 다른 모델로 다시 돌리도록 fallbacks="default" (Haiku 는 지원하지 않아 뺌)
  - 그래도 거절(stop_reason == "refusal")이면 내용을 읽지 않고 오류로 알림
"""
from typing import Any, Optional

import anthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import Field

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _text(content):
    """LangChain 메시지 내용(글자 또는 조각 목록)을 글자 하나로"""
    if isinstance(content, str):
        return content
    return "".join(c.get("text", "") if isinstance(c, dict) else str(c) for c in content)


def _to_messages(inp):
    """프롬프트 결과(문자열 · PromptValue · 메시지 목록) → LangChain 메시지 목록"""
    if hasattr(inp, "to_messages"):
        return inp.to_messages()
    if isinstance(inp, str):
        from langchain_core.messages import HumanMessage
        return [HumanMessage(content=inp)]
    return list(inp)


class ClaudeChat(BaseChatModel):
    """공식 anthropic SDK 로 Claude 를 부르는 LangChain 채팅 모델 — 다른 엔진과 같은 체인 코드에 끼워 쓰려고"""
    claude_model: str = "claude-opus-5-5"
    api_key: str = Field(default="", repr=False)
    effort: str = "medium"
    max_tokens: int = 16000

    @property
    def _llm_type(self) -> str:
        """LangChain 이 쓰는 모델 종류 이름"""
        return "anthropic-claude"

    @property
    def model_name(self) -> str:  # 에이전트들이 결과 기록에 llm.model_name 을 씀
        """결과 기록에 쓰는 모델 이름"""
        return self.claude_model

    def _request(self, messages, output_format=None, timeout=None):
        """timeout 을 주면 그 초로 끊고 SDK 의 자체 재시도도 끔 (llm.py 의 회복 층이 '일부러 낸 시간 초과' 에 씀, 2026-12-02)"""
        system = "\n\n".join(_text(m.content) for m in messages if m.type == "system")
        msgs = [{"role": "assistant" if m.type == "ai" else "user", "content": _text(m.content)}
                for m in messages if m.type != "system"]
        kw: dict[str, Any] = {"model": self.claude_model, "max_tokens": self.max_tokens, "messages": msgs,
                              "output_config": {"effort": self.effort}}
        if system:
            kw["system"] = system
        if "haiku" not in self.claude_model:  # Haiku 는 서버 쪽 대체 모델이 없음
            kw |= {"betas": [FALLBACK_BETA], "fallbacks": "default"}
        client = anthropic.Anthropic(api_key=self.api_key or None,
                                     **({"timeout": timeout, "max_retries": 0} if timeout else {}))
        try:
            if output_format is not None:
                r = client.beta.messages.parse(output_format=output_format, **kw)
            else:
                r = client.beta.messages.create(**kw)
        except anthropic.AuthenticationError as e:
            raise RuntimeError("Claude API 키가 맞지 않습니다 (.env 의 ANTHROPIC_API_KEY 확인)") from e
        except anthropic.RateLimitError as e:
            raise RuntimeError("Claude API 사용 한도에 걸렸습니다. 잠시 뒤 다시 하세요") from e
        except anthropic.APITimeoutError as e:   # APIConnectionError 의 하위라 먼저 잡음 — 회복 층이 '시간 초과' 로 알아보게
            raise TimeoutError("Claude API 응답 시간 초과" + (f" (제한 {timeout}초)" if timeout else "")) from e
        except anthropic.APIConnectionError as e:
            raise RuntimeError("Claude API 에 연결하지 못했습니다 (인터넷 확인)") from e
        if r.stop_reason == "refusal":
            cat = getattr(getattr(r, "stop_details", None), "category", None)
            raise RuntimeError(f"Claude 가 이 요청을 거절했습니다 (분류: {cat or '알 수 없음'})")
        return r

    def _generate(self, messages, stop: Optional[list[str]] = None, run_manager=None, **kwargs) -> ChatResult:
        """LangChain 의 일반 호출: Claude 답의 글 부분만 모아 돌려줌"""
        r = self._request(messages)
        text = "".join(b.text for b in r.content if b.type == "text")
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    def with_structured_output(self, schema, *, method=None, include_raw=False, **kwargs):  # method 는 다른 엔진과 같은 코드를 쓰려고 받기만 함
        """구조화 출력: Pydantic 틀(schema)을 Claude 의 output_format 으로 넘겨 검증된 객체를 받음"""
        def run(inp):
            """구조화 출력 한 번 실행 (include_raw 면 원래 응답도 같이)"""
            r = self._request(_to_messages(inp), output_format=schema)
            if include_raw:
                return {"raw": r, "parsed": r.parsed_output, "parsing_error": None}
            return r.parsed_output
        return RunnableLambda(run)
