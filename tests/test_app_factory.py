from __future__ import annotations

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from rag_hermes.app_factory import build_service
from rag_hermes.canonical_registry import CanonicalDocumentRegistry, CanonicalWriteThrough
from rag_hermes.qdrant_identity import mint_collection_token
from rag_hermes.qdrant_preflight import QdrantPreflightError
from rag_hermes.qdrant_repository import QdrantChunkRepository
from rag_hermes.retrieval import CanonicalAclSearch

_VERIFIED_SCHEMA = {
    "collection": "hermes_chunks_v1",
    "vector_name": "dense",
    "vector_size": 1024,
    "tenant_index": True,
    "verified_indexes": ["tenant_id"],
}
# Signed with a throwaway secret: no Qdrant is contacted in these tests, and
# the signature is only ever checked by the server.
_SECRET = "unit-test-signing-secret"
_QUERY_TOKEN = mint_collection_token(
    _SECRET, collection="hermes_chunks_v1", access="r", ttl_seconds=3600
)
_WRITE_TOKEN = mint_collection_token(
    _SECRET, collection="hermes_chunks_v1", access="prw", ttl_seconds=3600
)


class BuildServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._store = tempfile.TemporaryDirectory()
        self.addCleanup(self._store.cleanup)
        self.store_dir = self._store.name
        # Les tests de factory vérifient le câblage ; les octets du tokenizer
        # et son hash sont contrôlés séparément dans test_token_chunking_profile.
        profile = patch("rag_hermes.app_factory.LockedTokenChunker")
        self.profile = profile.start()
        self.addCleanup(profile.stop)
        self.profile.return_value = lambda document: []

    def qdrant_env(self, **extra: str) -> dict[str, str]:
        # Real collection-scoped JWTs: build_service refuses anything else, so
        # a fixture cannot accidentally wire an over-privileged credential.
        env = {
            "RAG_QDRANT_URL": "http://127.0.0.1:6333",
            "RAG_QDRANT_QUERY_API_KEY": _QUERY_TOKEN,
            "RAG_QDRANT_WRITE_API_KEY": _WRITE_TOKEN,
            "RAG_CANONICAL_STORE": self.store_dir,
            "RAG_TOKENIZER_LOCK": "locked-reranker.json",
            "RAG_TOKENIZER_FILE": "tokenizer.json",
        }
        env.update(extra)
        return env

    def test_qdrant_requires_a_pinned_tokenizer_profile(self) -> None:
        with patch("rag_hermes.app_factory.verify_collection_ready") as verify:
            verify.return_value = _VERIFIED_SCHEMA
            with self.assertRaisesRegex(ValueError, "RAG_TOKENIZER_LOCK"):
                build_service(env=self.qdrant_env(RAG_TOKENIZER_LOCK=""),
                              embed=lambda _text: [1.0, 0.0])
            verify.assert_not_called()

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_qdrant_factory_forwards_pinned_profile_to_service(self, verify) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        service = build_service(env=self.qdrant_env(), embed=lambda _text: [1.0, 0.0])
        self.profile.assert_called_once_with(
            lock_path="locked-reranker.json", tokenizer_path="tokenizer.json",
            tokenizer=None,
        )
        self.assertIs(service._chunker, self.profile.return_value)

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_qdrant_factory_uses_distinct_query_and_write_keys(self, verify) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        service = build_service(
            env=self.qdrant_env(),
            embed=lambda _text: [1.0, 0.0],
        )
        client = self.inner_repository(service)._client
        self.assertEqual(client._read._api_key, _QUERY_TOKEN)
        self.assertEqual(client._write._api_key, _WRITE_TOKEN)
        self.assertIsNot(client._read, client._write)
        verify.assert_called_once_with(client._read, "hermes_chunks_v1")

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_qdrant_factory_refuses_over_privileged_or_mismatched_tokens(self, verify) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        admin = "raw-admin-api-key-value"
        foreign = mint_collection_token(
            _SECRET, collection="other_collection", access="r", ttl_seconds=600
        )
        for extra, expected in (
            ({"RAG_QDRANT_QUERY_API_KEY": admin}, "RAG_QDRANT_QUERY_API_KEY"),
            ({"RAG_QDRANT_WRITE_API_KEY": admin}, "RAG_QDRANT_WRITE_API_KEY"),
            ({"RAG_QDRANT_QUERY_API_KEY": _WRITE_TOKEN}, "RAG_QDRANT_QUERY_API_KEY"),
            ({"RAG_QDRANT_WRITE_API_KEY": _QUERY_TOKEN}, "RAG_QDRANT_WRITE_API_KEY"),
            ({"RAG_QDRANT_QUERY_API_KEY": foreign}, "RAG_QDRANT_QUERY_API_KEY"),
            ({"RAG_QDRANT_QUERY_API_KEY": ""}, "RAG_QDRANT_QUERY_API_KEY"),
            ({"RAG_QDRANT_WRITE_API_KEY": "  "}, "RAG_QDRANT_WRITE_API_KEY"),
            ({"RAG_QDRANT_API_KEY": admin}, "RAG_QDRANT_API_KEY"),
        ):
            with self.subTest(extra=sorted(extra)):
                with self.assertRaises(ValueError) as caught:
                    build_service(env=self.qdrant_env(**extra), embed=lambda _text: [1.0, 0.0])
                message = str(caught.exception)
                self.assertIn(expected, message)
                for secret in (admin, _QUERY_TOKEN, _WRITE_TOKEN, _SECRET):
                    self.assertNotIn(secret, message)
        verify.assert_not_called()

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_qdrant_tokens_are_accepted_with_surrounding_whitespace(self, verify) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        service = build_service(
            env=self.qdrant_env(
                RAG_QDRANT_QUERY_API_KEY=f"\n{_QUERY_TOKEN} ",
                RAG_QDRANT_WRITE_API_KEY=f" {_WRITE_TOKEN}\n",
            ),
            embed=lambda _text: [1.0, 0.0],
        )
        client = self.inner_repository(service)._client
        self.assertEqual(client._read._api_key, _QUERY_TOKEN)
        self.assertEqual(client._write._api_key, _WRITE_TOKEN)

    def inner_repository(self, service) -> QdrantChunkRepository:  # noqa: ANN001
        """Dérouler barrière canonique -> write-through -> dépôt Qdrant."""
        barrier = service._repository
        assert isinstance(barrier, CanonicalAclSearch)
        write_through = barrier._ranked_search
        assert isinstance(write_through, CanonicalWriteThrough)
        repository = write_through._repository
        assert isinstance(repository, QdrantChunkRepository)
        return repository

    def test_without_qdrant_env_uses_in_memory_backend(self) -> None:
        service = build_service(env={})
        self.assertIsNone(service._repository)
        self.assertIsNone(service._generator)

    def test_generator_requires_base_url_and_model_together(self) -> None:
        for env in (
            {"RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1"},
            {"RAG_GENERATOR_MODEL": "qwen-local"},
        ):
            with self.subTest(env=env):
                with self.assertRaisesRegex(ValueError, "generator"):
                    build_service(env=env)

    def test_complete_generator_env_configures_in_memory_service(self) -> None:
        service = build_service(
            env={
                "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
                "RAG_GENERATOR_MODEL": "qwen-local",
                "RAG_GENERATOR_API_KEY": "test-key",
            }
        )

        self.assertIsNotNone(service._generator)
        self.assertEqual(type(service._generator).__name__, "OpenAICompatibleGenerator")

    def test_structured_format_requires_endpoint_and_strict_citations(self) -> None:
        for extra in ({}, {"RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
                           "RAG_GENERATOR_MODEL": "qwen-local"}):
            with self.subTest(extra=extra):
                with self.assertRaisesRegex(ValueError, "RAG_GENERATOR_FORMAT"):
                    build_service(env={"RAG_GENERATOR_FORMAT": "structured", **extra})
        service = build_service(env={
            "RAG_GENERATOR_FORMAT": "structured",
            "RAG_STRICT_CITATIONS": "1",
            "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
            "RAG_GENERATOR_MODEL": "qwen-local",
        })
        self.assertEqual(type(service._generator).__name__, "StructuredCitedGenerator")
        self.assertTrue(service._strict_citations)

    def test_structured_format_rejects_ambiguous_values_without_echo(self) -> None:
        for value in ("", "STRUCTURED", " structured ", "json", "SECRET_PLACEHOLDER"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "RAG_GENERATOR_FORMAT") as caught:
                    build_service(env={"RAG_GENERATOR_FORMAT": value})
                if value:
                    self.assertNotIn(value, str(caught.exception))

    @patch("rag_hermes.app_factory.verify_collection_ready", return_value=_VERIFIED_SCHEMA)
    def test_structured_format_reaches_persistent_service(self, _verify) -> None:
        service = build_service(
            env=self.qdrant_env(
                RAG_GENERATOR_FORMAT="structured", RAG_STRICT_CITATIONS="1",
                RAG_GENERATOR_BASE_URL="http://127.0.0.1:8000/v1",
                RAG_GENERATOR_MODEL="qwen-local",
            ), embed=lambda _text: [1.0, 0.0],
        )
        self.assertEqual(type(service._generator).__name__, "StructuredCitedGenerator")
        self.assertTrue(service._strict_citations)

    def test_strict_citations_is_opt_in_for_in_memory_service(self) -> None:
        self.assertFalse(build_service(env={})._strict_citations)
        self.assertFalse(build_service(env={"RAG_STRICT_CITATIONS": "0"})._strict_citations)
        self.assertTrue(build_service(env={"RAG_STRICT_CITATIONS": "1"})._strict_citations)

    def test_strict_citations_config_is_forwarded_to_persistent_service(self) -> None:
        with patch("rag_hermes.app_factory.verify_collection_ready", return_value=_VERIFIED_SCHEMA):
            service = build_service(
                env=self.qdrant_env(RAG_STRICT_CITATIONS="1"),
                embed=lambda _text: [1.0, 0.0],
            )
        self.assertTrue(service._strict_citations)

    def test_strict_citations_config_rejects_ambiguous_values(self) -> None:
        for value in ("", "true", "False", " 1", "2", "SECRET_PLACEHOLDER"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "RAG_STRICT_CITATIONS") as caught:
                    build_service(env={"RAG_STRICT_CITATIONS": value})
                if value == "SECRET_PLACEHOLDER":
                    self.assertNotIn(value, str(caught.exception))

    def test_top_k_defaults_to_one_and_reads_valid_env(self) -> None:
        default_service = build_service(env={})
        self.assertEqual(default_service._top_k, 1)

        configured = build_service(env={"RAG_TOP_K": "5"})
        self.assertEqual(configured._top_k, 5)

    def test_invalid_top_k_env_is_rejected(self) -> None:
        for value in ("0", "-3", "abc", "2.5"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "RAG_TOP_K"):
                    build_service(env={"RAG_TOP_K": value})

    def test_retrieval_k_defaults_and_reads_valid_env(self) -> None:
        default_service = build_service(env={})
        self.assertEqual(default_service._retrieval_k, 1)

        configured = build_service(env={"RAG_TOP_K": "3", "RAG_RETRIEVAL_K": "20"})
        self.assertEqual(configured._retrieval_k, 20)
        self.assertEqual(configured._top_k, 3)

    def test_invalid_retrieval_k_env_is_rejected(self) -> None:
        for value in ("0", "-1", "abc", "1.5"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "RAG_RETRIEVAL_K"):
                    build_service(env={"RAG_RETRIEVAL_K": value})

    def test_retrieval_k_smaller_than_top_k_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "retrieval_k"):
            build_service(env={"RAG_TOP_K": "5", "RAG_RETRIEVAL_K": "2"})

    def test_generator_api_key_whitespace_is_not_silently_stripped(self) -> None:
        malformed_credential = "TOPSECRET\n"

        with self.assertRaisesRegex(ValueError, "api_key") as captured:
            build_service(
                env={
                    "RAG_GENERATOR_BASE_URL": "http://127.0.0.1:8000/v1",
                    "RAG_GENERATOR_MODEL": "qwen-local",
                    "RAG_GENERATOR_API_KEY": malformed_credential,
                }
            )

        self.assertNotIn("TOPSECRET", str(captured.exception))

    def test_with_qdrant_url_but_no_embedder_refuses_to_start(self) -> None:
        with self.assertRaisesRegex(ValueError, "embedding"):
            build_service(
                env=self.qdrant_env(),
                embed=None,
            )

    def test_qdrant_without_canonical_store_refuses_to_start(self) -> None:
        """SEC-01 : l'index ne peut pas être sa propre autorité ACL."""
        with self.assertRaisesRegex(ValueError, "RAG_CANONICAL_STORE"):
            build_service(
                env={"RAG_QDRANT_URL": "http://127.0.0.1:6333"},
                embed=lambda _text: [1.0, 0.0],
            )

    def test_canonical_store_must_be_an_existing_absolute_directory(self) -> None:
        for value in ("relative/store", f"{self.store_dir}/absent"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "canonical store directory"):
                    build_service(
                        env=self.qdrant_env(RAG_CANONICAL_STORE=value),
                        embed=lambda _text: [1.0, 0.0],
                    )

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_qdrant_service_is_wrapped_in_the_canonical_barrier(self, verify) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        service = build_service(
            env=self.qdrant_env(), embed=lambda _text: [1.0, 0.0]
        )

        barrier = service._repository
        self.assertIs(type(barrier), CanonicalAclSearch)
        # Le seuil de la barrière doit égaler celui du service, sinon un
        # candidat sous le seuil changerait une erreur ACL en abstention.
        self.assertEqual(barrier.minimum_score, service._minimum_score)
        registry = CanonicalDocumentRegistry(self.store_dir)
        self.assertEqual(registry.documents(), {})
        self.assertIsInstance(self.inner_repository(service), QdrantChunkRepository)

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_retrieval_k_above_the_canonical_scan_budget_refuses_startup(
        self, verify
    ) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        with self.assertRaisesRegex(ValueError, "canonical scan budget"):
            build_service(
                env=self.qdrant_env(RAG_TOP_K="1", RAG_RETRIEVAL_K="129"),
                embed=lambda _text: [1.0, 0.0],
            )
        service = build_service(
            env=self.qdrant_env(RAG_TOP_K="1", RAG_RETRIEVAL_K="128"),
            embed=lambda _text: [1.0, 0.0],
        )
        self.assertEqual(service._retrieval_k, 128)

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_with_qdrant_url_and_embedder_builds_repository_backed_service(
        self, verify
    ) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        service = build_service(
            env=self.qdrant_env(RAG_QDRANT_COLLECTION="hermes_chunks_v1"),
            embed=lambda text: [1.0, 0.0],
        )
        self.assertIsNotNone(service._repository)
        verify.assert_called_once()
        # The verified dense size is handed to the repository: the dense-only
        # path cannot read collection metadata by itself.
        self.assertEqual(self.inner_repository(service)._vector_size, 1024)

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_qdrant_lock_directory_must_be_absolute_and_is_forwarded(self, verify) -> None:
        verify.return_value = _VERIFIED_SCHEMA
        with self.assertRaisesRegex(ValueError, "lock directory"):
            build_service(
                env=self.qdrant_env(RAG_QDRANT_LOCK_DIR="relative/locks"),
                embed=lambda _text: [1.0, 0.0],
            )
        with tempfile.TemporaryDirectory() as directory:
            service = build_service(
                env=self.qdrant_env(RAG_QDRANT_LOCK_DIR=directory),
                embed=lambda _text: [1.0, 0.0],
            )
            self.assertEqual(self.inner_repository(service)._lock_dir, Path(directory))

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_misconfigured_qdrant_collection_refuses_startup(self, verify) -> None:
        verify.side_effect = QdrantPreflightError(
            "tenant_id must declare is_tenant=true"
        )
        with self.assertRaisesRegex(QdrantPreflightError, "is_tenant"):
            build_service(
                env=self.qdrant_env(),
                embed=lambda text: [1.0, 0.0],
            )

    @patch("rag_hermes.app_factory.verify_collection_ready")
    def test_embed_lock_env_builds_locked_embedder_lazily_without_loading_model(
        self, verify
    ) -> None:
        # RAG_EMBED_LOCK is an explicit operator opt-in; no model is loaded at
        # build time (lazy), so this stays offline-safe.
        verify.return_value = _VERIFIED_SCHEMA
        service = build_service(
            env=self.qdrant_env(RAG_EMBED_LOCK="manifests/locks/bge-m3.lock.json"),
        )
        self.assertIsNotNone(service._repository)
        verify.assert_called_once()


class BuildBaselineGeneratorTests(unittest.TestCase):
    def test_no_baseline_env_returns_none(self) -> None:
        from rag_hermes.app_factory import build_baseline_generator

        self.assertIsNone(build_baseline_generator(env={}))

    def test_baseline_requires_base_url_and_model_together(self) -> None:
        from rag_hermes.app_factory import build_baseline_generator

        for env in (
            {"RAG_BASELINE_BASE_URL": "http://127.0.0.1:8001/v1"},
            {"RAG_BASELINE_MODEL": "qwen-local"},
        ):
            with self.subTest(env=env):
                with self.assertRaises(ValueError):
                    build_baseline_generator(env=env)

    def test_complete_baseline_env_builds_closed_book_generator(self) -> None:
        from rag_hermes.app_factory import build_baseline_generator
        from rag_hermes.closed_book import ClosedBookGenerator

        gen = build_baseline_generator(
            env={
                "RAG_BASELINE_BASE_URL": "http://127.0.0.1:8001/v1",
                "RAG_BASELINE_MODEL": "qwen-local",
                "RAG_BASELINE_API_KEY": "test-key",
            }
        )
        self.assertIsInstance(gen, ClosedBookGenerator)

    def test_baseline_rejects_non_loopback_http(self) -> None:
        from rag_hermes.app_factory import build_baseline_generator

        with self.assertRaises(ValueError):
            build_baseline_generator(
                env={
                    "RAG_BASELINE_BASE_URL": "http://evil.example.com/v1",
                    "RAG_BASELINE_MODEL": "qwen-local",
                }
            )

    def test_baseline_api_key_whitespace_is_not_silently_stripped(self) -> None:
        from rag_hermes.app_factory import build_baseline_generator

        malformed_credential = "bad\nkey"
        with self.assertRaises(ValueError):
            build_baseline_generator(
                env={
                    "RAG_BASELINE_BASE_URL": "http://127.0.0.1:8001/v1",
                    "RAG_BASELINE_MODEL": "qwen-local",
                    "RAG_BASELINE_API_KEY": malformed_credential,
                }
            )


if __name__ == "__main__":
    unittest.main()
