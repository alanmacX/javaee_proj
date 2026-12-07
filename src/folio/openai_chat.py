from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_openai import ChatOpenAI


class OpenAICompatibleChat(ChatOpenAI):
    """OpenAI Chat Completions adapter supporting reasoning_content and public_summary."""

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        messages = self._convert_input(input_).to_messages()
        payload = super()._get_request_payload(messages, stop=stop, **kwargs)

        thinking = (payload.get("extra_body") or {}).get("thinking", {})
        replay_reasoning = bool(payload.get("tools")) and thinking.get("type") != "disabled"
        last_human_idx = -1
        for idx, message in enumerate(messages):
            if isinstance(message, HumanMessage):
                last_human_idx = idx

        for idx, (message, wire_message) in enumerate(
            zip(messages, payload["messages"], strict=True)
        ):
            if wire_message["role"] in {"system", "assistant"} and isinstance(
                wire_message["content"], list
            ):
                wire_message["content"] = message.text
            # Replay reasoning_content only within the current user turn's tool-call loop.
            if replay_reasoning and idx > last_human_idx and isinstance(message, AIMessage):
                reasoning = message.additional_kwargs.get("reasoning_content")
                if isinstance(reasoning, str):
                    wire_message["reasoning_content"] = reasoning
        return payload

    def _create_chat_result(self, response, generation_info=None):
        result = super()._create_chat_result(response, generation_info)
        choices = response["choices"] if isinstance(response, dict) else response.choices
        for generation, choice in zip(result.generations, choices, strict=True):
            if isinstance(choice, dict):
                message = choice.get("message") or {}
                reasoning = message.get("reasoning_content")
                public_summary = message.get("public_summary")
            else:
                reasoning = getattr(choice.message, "reasoning_content", None)
                public_summary = getattr(choice.message, "public_summary", None)
            if isinstance(reasoning, str) and isinstance(generation.message, AIMessage):
                generation.message.additional_kwargs["reasoning_content"] = reasoning
            if (
                isinstance(public_summary, dict)
                and public_summary.get("source") == "provider_public_summary"
                and isinstance(public_summary.get("text"), str)
            ):
                generation.message.additional_kwargs["public_summary"] = dict(public_summary)
        return result

    def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class, base_generation_info):
        result = super()._convert_chunk_to_generation_chunk(
            chunk, default_chunk_class, base_generation_info
        )
        choices = chunk.get("choices") or []
        if result and choices and isinstance(result.message, AIMessageChunk):
            delta = choices[0].get("delta") or {}
            reasoning = delta.get("reasoning_content")
            if isinstance(reasoning, str):
                result.message.additional_kwargs["reasoning_content"] = reasoning
            public_summary = delta.get("public_summary")
            if isinstance(public_summary, dict):
                source = public_summary.get("source")
                part = (
                    {"source": source, "text": public_summary.get("text", "")}
                    if source in {None, "provider_public_summary"}
                    else {"invalid": True}
                )
                # Lists concatenate across chunks; repeated source labels must not concatenate.
                result.message.additional_kwargs["public_summary_parts"] = [part]
        return result
