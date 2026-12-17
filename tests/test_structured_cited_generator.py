from __future__ import annotations

import json
import unittest

from rag_hermes.acl import Chunk
from rag_hermes.answering import answer_from_evidence
from rag_hermes.generator import (
    ABSTENTION_ANSWER,
    GenerationError,
    StructuredCitedGenerator,
)


class CapturingTransport:
    def __init__(self, content) -> None:
        self.content = content
        self.calls = []

    def __call__(self, request, *, timeout: float) -> bytes:
        self.calls.append((request, timeout))
        payload = {"choices": [{"finish_reason": "stop", "message": {"content": self.content}}]}
        return json.dumps(payload).encode("utf-8")


def unavailable_transport(request, *, timeout: float) -> bytes:
    raise OSError("connection refused")


def chunk(chunk_id: str, document_id: str, text: str) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        document_id=document_id,
        text=text,
        tenant_id="public",
        visibility="public",
        owner_id="",
        allowed_groups=(),
        allowed_users=(),
        classification=0,
        acl_version=1,
        doc_version=1,
        source_sha="a" * 64,
        source_uri="file:///guide.md",
    )


def two_chunks() -> tuple[Chunk, ...]:
    return (
        chunk("g:1", "guide", "Installez Hermes avec pipx install hermes-agent."),
        chunk("g:2", "guide", "Mettez a jour avec hermes update."),
    )


def structured(content) -> CapturingTransport:
    return CapturingTransport(json.dumps(content, ensure_ascii=False))


class StructuredCitedGeneratorTests(unittest.TestCase):
    def test_renders_cited_claims_into_marked_text(self) -> None:
        transport = structured(
            {
                "abstain": False,
                "claims": [
                    {"text": "Installez avec pipx install hermes-agent.", "source_ids": ["S1"]},
                    {"text": "Mettez a jour avec hermes update.", "source_ids": ["S2"]},
                ],
            }
        )
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1", model="qwen-local", transport=transport
        )

        answer = generator("Comment installer ?", two_chunks())

        self.assertEqual(
            answer,
            "Installez avec pipx install hermes-agent. [S1]\n"
            "Mettez a jour avec hermes update. [S2]",
        )

    def test_rendered_answer_passes_downstream_strict_citation_gate(self) -> None:
        transport = structured(
            {"abstain": False, "claims": [{"text": "Installez avec pipx.", "source_ids": ["S1"]}]}
        )
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1", model="qwen-local", transport=transport
        )
        evidence = two_chunks()

        trace = answer_from_evidence(
            "Comment installer ?", evidence, generator=generator, strict_citations=True
        )

        self.assertFalse(trace.response.abstained)
        self.assertEqual([c.chunk_id for c in trace.response.citations], ["g:1"])

    def test_payload_declares_schema_with_only_window_source_ids(self) -> None:
        transport = structured({"abstain": True, "claims": []})
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            api_key="placeholder-generator-key",
            transport=transport,
        )

        generator("Question", two_chunks())

        request, timeout = transport.calls[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8000/v1/chat/completions")
        payload = json.loads(request.data)
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual(payload["max_tokens"], 512)
        self.assertIs(payload["response_format"]["json_schema"]["strict"], True)
        schema = payload["response_format"]["json_schema"]["schema"]
        enum = schema["properties"]["claims"]["items"]["properties"]["source_ids"]["items"]["enum"]
        self.assertEqual(enum, ["S1", "S2"])
        prompt = payload["messages"][1]["content"]
        self.assertNotIn("file:///guide.md", prompt)

    def test_abstain_true_returns_exact_sentinel(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured({"abstain": True, "claims": []}),
        )
        self.assertEqual(generator("Question", two_chunks()), ABSTENTION_ANSWER)

    def test_source_id_outside_window_fails_closed_without_leaking_text(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": False, "claims": [{"text": "Secret leak", "source_ids": ["S9"]}]}
            ),
        )
        with self.assertRaises(GenerationError) as caught:
            generator("Question", two_chunks())
        self.assertNotIn("Secret leak", str(caught.exception))

    def test_claim_text_with_embedded_marker_is_rejected(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": False, "claims": [{"text": "Reponse [S1].", "source_ids": ["S1"]}]}
            ),
        )
        with self.assertRaises(GenerationError):
            generator("Question", two_chunks())

    def test_duplicate_source_ids_in_claim_are_rejected(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": False, "claims": [{"text": "Reponse.", "source_ids": ["S1", "S1"]}]}
            ),
        )
        with self.assertRaises(GenerationError):
            generator("Question", two_chunks())

    def test_claim_text_with_newline_or_control_char_is_rejected(self) -> None:
        for bad_text in (
            "Fait sans source.\nAutre ligne.",
            "Avec tabulation\tcachee.",
            "Avec nul\x00.",
            "Avec retour\r chariot.",
        ):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_bidi_or_zero_width_format_char_is_rejected(self) -> None:
        for bad_text in ("Texte\u202einverse", "Zero\u200bwidth", "Bom\ufeffici"):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_unicode_bracket_or_homoglyph_marker_is_rejected(self) -> None:
        for bad_text in (
            "Selon \uff3bS9\uff3d la reponse",
            "Selon \u3010S9\u3011 la reponse",
            "Selon \u27e6S9\u27e7 la reponse",
            "Selon [\u04059] la reponse",
            "Selon \u23a1S9\u23a4 la reponse",
            "Selon \u231cS9\u231d la reponse",
            "Selon \u231eS9\u231f la reponse",
            "Selon <S9> la reponse",
            "Selon {S9} la reponse",
        ):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_enclosing_or_overlay_combining_mark_is_rejected(self) -> None:
        for bad_text in (
            "Chiffre confirme par la source 9\u20de",
            "Selon la reference 9\u20e3",
            "voir la note S9\u20dd",
            "note S\u0338",
            "valeur 9\u0488",
        ):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_parenthesized_source_marker_is_rejected(self) -> None:
        for bad_text in (
            "Le marche a double (S9)",
            "Voir ( S 9 )",
            "Comme indique (s42) plus haut",
        ):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_plain_footnote_number_is_accepted(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": False, "claims": [{"text": "Voir la note (9) plus bas.", "source_ids": ["S1"]}]}
            ),
        )
        self.assertEqual(generator("Question", two_chunks()), "Voir la note (9) plus bas. [S1]")

    def test_claim_text_with_homoglyph_or_fullwidth_s_token_is_rejected(self) -> None:
        for bad_text in (
            "Le taux est \uff33\uff19",      # fullwidth S + fullwidth 9
            "Le taux est \uff339",          # fullwidth S + ASCII 9
            "Le taux est \u04059",          # cyrillic Ѕ + 9
            "Le taux est \u02e29",          # modifier letter small s + 9
            "Le taux est \u0455 9",         # cyrillic dze small + 9
        ):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_non_latin_script_is_rejected(self) -> None:
        for bad_text in ("Texte \u4e2d\u6587 ici", "Mot \u0633\u0644\u0627\u0645"):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_accented_s_source_token_is_rejected(self) -> None:
        for s_letter in "\u015a\u015b\u015e\u015f\u0160\u0161\u0218\u0219":
            bad_text = "Le taux est " + s_letter + "9"
            with self.subTest(s_letter=s_letter):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_accented_s_without_digit_is_accepted(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": False, "claims": [{"text": "La ville de Kra\u015bnik est petite.", "source_ids": ["S1"]}]}
            ),
        )
        self.assertEqual(
            generator("Question", two_chunks()), "La ville de Kra\u015bnik est petite. [S1]"
        )

    def test_eszett_and_oe_ligature_prose_is_accepted(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": False, "claims": [{"text": "Le c\u0153ur et la gro\u00dfe rue.", "source_ids": ["S2"]}]}
            ),
        )
        self.assertEqual(
            generator("Question", two_chunks()), "Le c\u0153ur et la gro\u00dfe rue. [S2]"
        )

    def test_claim_text_with_source_token_in_any_enclosure_is_rejected(self) -> None:
        for bad_text in (
            "Le chiffre a baisse \u1438S9\u1433",   # arrowhead Lo letters rendering as <S9>
            "Le chiffre a baisse \u00abS9\u00bb",   # guillemets «S9»
            "Comme montre |S9| ici",                # vertical bars
            "Comme montre /S9/ ici",                # slashes
            "Reference bare S9 sans delim",         # bare standalone S9
            "Voir s 42 plus loin",                  # spaced s 42
        ):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_guillemets_without_source_token_are_accepted(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": False, "claims": [{"text": "On parle de \u00ab l'agent \u00bb ici.", "source_ids": ["S2"]}]}
            ),
        )
        self.assertEqual(generator("Question", two_chunks()), "On parle de \u00ab l'agent \u00bb ici. [S2]")

    def test_typographic_prose_is_accepted(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {
                    "abstain": False,
                    "claims": [
                        {
                            "text": "Hermès coûte 5 € ; « l'agent » s'installe \u2014 simplement.",
                            "source_ids": ["S1"],
                        }
                    ],
                }
            ),
        )
        answer = generator("Question", two_chunks())
        self.assertEqual(
            answer,
            "Hermès coûte 5 € ; « l'agent » s'installe \u2014 simplement. [S1]",
        )

    def test_claim_text_with_line_or_paragraph_separator_is_rejected(self) -> None:
        for bad_text in ("Ligne un\u2028Ligne deux sans source", "Para un\u2029Para deux"):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_claim_text_with_plain_parentheses_is_accepted(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {
                    "abstain": False,
                    "claims": [
                        {"text": "Hermes (l'agent) s'installe via pipx.", "source_ids": ["S1"]}
                    ],
                }
            ),
        )
        answer = generator("Question", two_chunks())
        self.assertEqual(answer, "Hermes (l'agent) s'installe via pipx. [S1]")

    def test_claim_text_with_lookalike_citation_marker_is_rejected(self) -> None:
        for bad_text in (
            "Prouve par la source 9 [s9]",
            "Selon [S 9]",
            "cf [S42 ]",
            "voir [ S1 ]",
            "ref [S1]",
        ):
            with self.subTest(bad_text=bad_text):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(
                        {"abstain": False, "claims": [{"text": bad_text, "source_ids": ["S1"]}]}
                    ),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_abstain_true_with_claims_is_contradictory_and_rejected(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured(
                {"abstain": True, "claims": [{"text": "x", "source_ids": ["S1"]}]}
            ),
        )
        with self.assertRaises(GenerationError):
            generator("Question", two_chunks())

    def test_answered_with_no_claims_is_rejected(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured({"abstain": False, "claims": []}),
        )
        with self.assertRaises(GenerationError):
            generator("Question", two_chunks())

    def test_wrong_shape_or_fields_fail_closed(self) -> None:
        bad = (
            {"abstain": False},
            {"abstain": False, "claims": "nope"},
            {"abstain": False, "claims": [{"text": "x"}]},
            {"abstain": False, "claims": [{"text": "", "source_ids": ["S1"]}]},
            {"abstain": "false", "claims": []},
            {"abstain": False, "claims": [{"text": "x", "source_ids": "S1"}]},
            {"abstain": False, "claims": [{"text": "x", "source_ids": []}]},
            {"claims": []},
            [1, 2, 3],
        )
        for content in bad:
            with self.subTest(content=content):
                generator = StructuredCitedGenerator(
                    base_url="http://127.0.0.1:8000/v1",
                    model="qwen-local",
                    transport=structured(content),
                )
                with self.assertRaises(GenerationError):
                    generator("Question", two_chunks())

    def test_non_json_content_fails_closed(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=CapturingTransport("not json at all"),
        )
        with self.assertRaises(GenerationError):
            generator("Question", two_chunks())

    def test_transport_failure_is_normalized_without_leaking_detail(self) -> None:
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=unavailable_transport,
        )
        with self.assertRaisesRegex(GenerationError, "unavailable") as caught:
            generator("Question", two_chunks())
        self.assertNotIn("connection refused", str(caught.exception))

    def test_oversized_response_refused_before_parsing(self) -> None:
        class Oversized:
            def __call__(self, request, *, timeout):
                return b"x" * 1_000_001

        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1", model="qwen-local", transport=Oversized()
        )
        with self.assertRaisesRegex(GenerationError, "too large"):
            generator("Question", two_chunks())

    def test_rejects_insecure_url(self) -> None:
        with self.assertRaisesRegex(ValueError, "base_url"):
            StructuredCitedGenerator(base_url="http://api.example.com/v1", model="m")

    def test_too_many_claims_rejected(self) -> None:
        claims = [{"text": f"c{i}", "source_ids": ["S1"]} for i in range(13)]
        generator = StructuredCitedGenerator(
            base_url="http://127.0.0.1:8000/v1",
            model="qwen-local",
            transport=structured({"abstain": False, "claims": claims}),
        )
        with self.assertRaises(GenerationError):
            generator("Question", two_chunks())


if __name__ == "__main__":
    unittest.main()
