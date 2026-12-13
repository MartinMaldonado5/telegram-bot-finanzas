import base64

import pytest

from config import settings
from models import ExtractedTransaction
from services import vision


def test_vision_client_uses_gpt6_luna_with_responses_api(monkeypatch: pytest.MonkeyPatch):
    captured = {}
    sentinel = object()

    class FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def with_structured_output(self, schema):
            captured["schema"] = schema
            return sentinel

    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "openai_vision_model", "gpt-6-luna")
    monkeypatch.setattr(vision, "ChatOpenAI", FakeChatOpenAI)
    vision._build_vision_structured_llm.cache_clear()
    try:
        assert vision._get_vision_llm() is sentinel
    finally:
        vision._build_vision_structured_llm.cache_clear()

    assert captured["model"] == "gpt-6-luna"
    assert captured["use_responses_api"] is True
    assert captured["reasoning_effort"] == "low"
    assert captured["schema"] is ExtractedTransaction


@pytest.mark.asyncio
async def test_pdf_is_sent_as_responses_file_input_for_visual_page_analysis(monkeypatch: pytest.MonkeyPatch):
    pdf_bytes = b"%PDF-simulated-scanned-receipt"
    captured = {}

    class FakeModel:
        async def ainvoke(self, messages):
            captured["content"] = messages[0].content
            return ExtractedTransaction(
                monto=37.50,
                tipo="egreso",
                categoria="Entretenimiento",
                descripcion="Gemini AI Pro",
                fecha="2026-12-09",
                moneda="PEN",
                confianza="alta",
            )

    monkeypatch.setattr(vision, "_get_vision_llm", lambda: FakeModel())
    result = await vision.analizar_recibo_con_ia(
        pdf_bytes,
        "application/pdf",
        caption="Suscripción mensual",
        filename="gemini.pdf",
    )

    file_block = next(block for block in captured["content"] if block["type"] == "file")
    assert file_block["file"]["filename"] == "gemini.pdf"
    assert file_block["file"]["detail"] == "high"
    assert file_block["file"]["file_data"] == (
        "data:application/pdf;base64," + base64.b64encode(pdf_bytes).decode("ascii")
    )
    assert "incluidas las escaneadas" in captured["content"][0]["text"]
    assert result["monto"] == pytest.approx(37.50)


@pytest.mark.asyncio
async def test_image_uses_high_detail_data_url(monkeypatch: pytest.MonkeyPatch):
    image_bytes = b"image-bytes"
    captured = {}

    class FakeModel:
        async def ainvoke(self, messages):
            captured["content"] = messages[0].content
            return ExtractedTransaction(
                monto=25,
                tipo="egreso",
                categoria="Comida",
                descripcion="Almuerzo",
                fecha="2026-12-09",
                moneda="PEN",
            )

    monkeypatch.setattr(vision, "_get_vision_llm", lambda: FakeModel())
    await vision.analizar_recibo_con_ia(image_bytes, "image/jpeg")

    image_block = next(block for block in captured["content"] if block["type"] == "image_url")
    assert image_block["image_url"]["detail"] == "high"
    assert image_block["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.asyncio
async def test_oversized_media_is_rejected_before_model_call(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(vision, "_get_vision_llm", lambda: pytest.fail("model must not be invoked"))
    with pytest.raises(ValueError, match="20 MB"):
        await vision.analizar_recibo_con_ia(b"x" * (vision.MAX_RECEIPT_BYTES + 1), "image/jpeg")
