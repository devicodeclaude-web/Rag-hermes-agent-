"""CPU restore gates: deliberately small synthetic producer, never the locked corpus."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rag_hermes.acl import AuthorizationContext, Chunk
from rag_hermes.index_integrity import verify_index_snapshot
from rag_hermes.qdrant_filter_eval import payload_matches_filter
from rag_hermes.qdrant_store import chunk_to_point
from scripts import g1_qdrant_restore as restore


def require_supported_filter(query_filter):
    """Accept only conditions modeled by this test oracle, never infer denial."""
    if type(query_filter) is not dict or not ({"must", "min_should"} & query_filter.keys()):
        raise ValueError("unsupported test filter")
    if query_filter.keys() - {"must", "min_should", "comment"}:
        raise ValueError("unsupported test filter operator")
    if "comment" in query_filter and type(query_filter["comment"]) is not str:
        raise ValueError("unsupported comment")
    must = query_filter.get("must", [])
    if type(must) is not list:
        raise ValueError("unsupported must")
    minimum = query_filter.get("min_should")
    if minimum is not None:
        if (type(minimum) is not dict or set(minimum) != {"conditions", "min_count"}
                or type(minimum["conditions"]) is not list
                or not minimum["conditions"]
                or type(minimum["min_count"]) is not int
                or not 1 <= minimum["min_count"] <= len(minimum["conditions"])):
            raise ValueError("unsupported min_should")
    if not must and minimum is None:
        raise ValueError("empty test filter")
    for condition in must + (minimum["conditions"] if minimum is not None else []):
        if type(condition) is not dict:
            raise ValueError("unsupported condition")
        if "must" in condition or "min_should" in condition:
            require_supported_filter(condition)
        elif set(condition) == {"key", "match"} and type(condition["match"]) is dict:
            key, match = condition["key"], condition["match"]
            if (set(match) == {"value"}
                    and ((key in {"tenant_id", "visibility", "owner_id"}
                          and type(match["value"]) is str and bool(match["value"]))
                         or (key == "tombstone" and type(match["value"]) is bool))):
                continue
            if (set(match) == {"any"} and key in {"allowed_user_ids", "allowed_group_ids"}
                    and type(match["any"]) is list and bool(match["any"])
                    and all(type(value) is str and value for value in match["any"])):
                continue
            raise ValueError("unsupported match operand")
        elif set(condition) == {"key", "range"} and condition["key"] == "classification":
            bounds = condition["range"]
            if (type(bounds) is dict and set(bounds) == {"lte"}
                    and type(bounds["lte"]) is int and bounds["lte"] >= 0):
                continue
            raise ValueError("unsupported range operand")
        else:
            raise ValueError("unsupported test filter condition")


class FakeQdrant:
    def __init__(self, chunks):
        self.points = [chunk_to_point(c, [1.0] * 1024, sparse_weights={"42": 1.0})
                       for c in chunks]
        self.pages = None
        self.calls = []
        self.names = ()
        self.alias = False
        self.version = "1.19.0"
        self.metadata = {
            "status": "green", "optimizer_status": "ok",
            "config": {"params": {"vectors": {"dense": {"size": 1024, "distance": "Cosine"}},
                                  "sparse_vectors": {"sparse": {}}}},
            "payload_schema": {entry["field_name"]: {
                "data_type": entry["field_schema"] if isinstance(entry["field_schema"], str)
                else entry["field_schema"]["type"],
                "params": {"is_tenant": True} if entry["field_name"] == "tenant_id" else {},
            } for entry in json.loads((Path(__file__).parents[1] / "qdrant/payload-indexes.json").read_text())["payload_indexes"]},
        }
        self.count = len(self.points)
        self.upload_error = None
        self.query_hits = None

    def list_collections(self):
        self.calls.append("list")
        return self.names

    def collection_exists(self, name):
        self.calls.append("exists")
        return self.alias

    def upload_snapshot(self, name, snapshot, *, checksum, priority):
        self.calls.append(("upload", name, checksum, priority))
        if self.upload_error:
            raise self.upload_error

    def count_exact(self, name):
        self.calls.append("count_exact")
        return self.count

    def scroll_page(self, name, *, limit=100, offset=None):
        self.calls.append(("scroll", offset))
        if self.pages is not None:
            return self.pages[offset]
        start = offset or 0
        data = [{"id": p["id"], "payload": p["payload"]} for p in self.points]
        return data[start:start + limit], (start + limit if start + limit < len(data) else None)

    def get_collection(self, name):
        self.calls.append("metadata")
        return self.metadata

    def read_vectors(self, name, ids):
        return [p for p in self.points if p["id"] in ids]

    def query_route(self, name, route, vector, query_filter):
        self.calls.append(("query", route, query_filter))
        require_supported_filter(query_filter)
        if self.query_hits is not None:
            return self.query_hits(route, query_filter)
        return [{"id": p["id"], "payload": p["payload"]} for p in self.points
                if payload_matches_filter(p["payload"], query_filter)]


def producer():
    return [Chunk(f"chunk-{i}", f"doc-{i // 2}", f"text-{i}", "tenant-a", "private", (), (),
                  "owner", 0, 1, "a" * 64) for i in range(4)]


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.snapshot = Path(self.tmp.name) / "synthetic.snapshot"
        self.snapshot.write_bytes(b"not a real snapshot: fake-client tests only")
        self.sha = hashlib.sha256(self.snapshot.read_bytes()).hexdigest()
        self.chunks = producer()
        self.client = FakeQdrant(self.chunks)
        self.digest = verify_index_snapshot(self.chunks,
            [{"id": p["id"], "payload": p["payload"]} for p in self.client.points]).payload_sha256
        self.options = dict(client=self.client, snapshot=self.snapshot, checksum=self.sha,
            target="synthetic_restored", original="synthetic_source", chunks=self.chunks,
            expected_digest=self.digest, expected_count=4, expected_documents=2,
            probe={"dense": [1.0] * 1024, "sparse": {"indices": [42], "values": [1.0]}},
            context=AuthorizationContext("tenant-a", "owner", (), 0),
            forged=AuthorizationContext("forged", "intruder", (), 0))

    def run_restore(self, **overrides):
        return restore.restore_snapshot(**(self.options | overrides))

    def test_refuse_empreinte_absente_ou_divergente(self):
        for digest in ("", "0" * 64, "not-a-hash"):
            with self.subTest(digest=digest), self.assertRaisesRegex(restore.RestoreBlocked, "G-R1"):
                self.run_restore(checksum=digest)
            self.assertEqual(self.client.calls, [])

    def test_refuse_collection_ou_alias_existant(self):
        for names, alias in ((("synthetic_restored",), False), ((), True)):
            self.client.calls.clear()
            self.client.names, self.client.alias = names, alias
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R4"):
                self.run_restore()
            self.assertFalse(any(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls))
        self.client.names, self.client.alias = (), False

    def test_refuse_priorite_par_defaut(self):
        with self.assertRaisesRegex(restore.RestoreBlocked, "G-R5"):
            self.run_restore(priority="replica")
        self.assertFalse(any(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls))
        self.client.calls.clear()
        self.run_restore()
        self.assertIn(("upload", "synthetic_restored", self.sha, "snapshot"), self.client.calls)

    def test_refuse_version_de_serveur_non_epinglee(self):
        self.client.version = "1.20.0"
        with self.assertRaisesRegex(restore.RestoreBlocked, "G-R2"):
            self.run_restore()
        self.assertEqual(self.client.calls, [])

    def test_refuse_environnement_qdrant_herite(self):
        with patch.dict("os.environ", {"QDRANT__CLUSTER__ENABLED": "true", "QDRANT__STORAGE__STORAGE_PATH": "/bad"}):
            env = restore.isolated_environment(Path(self.tmp.name) / "storage", (6333, 6334, 6335))
        self.assertEqual(env["QDRANT__CLUSTER__ENABLED"], "false")
        self.assertEqual(env["QDRANT__STORAGE__STORAGE_PATH"], str(Path(self.tmp.name) / "storage"))
        self.assertEqual(env["QDRANT__SERVICE__ENABLE_SNAPSHOT_URL_RECOVERY"], "false")

    def test_compte_exact_divergent_fait_echouer(self):
        for number in (0, 3, 5):
            self.client.calls.clear()
            self.client.count = number
            with self.subTest(count=number), self.assertRaisesRegex(restore.RestoreBlocked, "G-R6"):
                self.run_restore()
        self.client.count = 4

    def test_inventaire_incomplet_fait_echouer(self):
        for points in (self.client.points[:2], self.client.points[:-1]):
            self.client.pages = {None: ([{"id": p["id"], "payload": p["payload"]} for p in points], None)}
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R7"):
                self.run_restore()
        self.client.pages = None

    def test_pagination_suivie_jusqu_a_la_fin(self):
        data = [{"id": p["id"], "payload": p["payload"]} for p in self.client.points]
        self.client.pages = {None: (data[:1], 17), 17: (data[1:3], 18), 18: (data[3:], None)}
        self.run_restore()
        self.assertEqual([x for x in self.client.calls if isinstance(x, tuple) and x[0] == "scroll"],
                         [("scroll", None), ("scroll", 17), ("scroll", 18),
                          ("scroll", None), ("scroll", 17), ("scroll", 18)])

    def test_schema_divergent_fait_echouer(self):
        for keys, value in ((["config", "params", "vectors", "dense", "size"], 512),
                            (["config", "params", "vectors", "dense", "distance"], "Dot"),
                            (["config", "params", "sparse_vectors"], {})):
            self.client.metadata = copy.deepcopy(FakeQdrant(self.chunks).metadata)
            obj = self.client.metadata
            for key in keys[:-1]:
                obj = obj[key]
            obj[keys[-1]] = value
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R8"):
                self.run_restore()

    def test_index_de_payload_manquant_fait_echouer(self):
        for alteration in ("missing", "tenant"):
            self.client.metadata = copy.deepcopy(FakeQdrant(self.chunks).metadata)
            schema = self.client.metadata["payload_schema"]
            if alteration == "missing":
                schema.pop("classification")
            else:
                schema["tenant_id"]["params"] = {}
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R9"):
                self.run_restore()

    def test_metadonnees_acl_manquantes_font_echouer(self):
        for field in ("owner_id", "allowed_user_ids", "source_sha"):
            self.client.points = copy.deepcopy(FakeQdrant(self.chunks).points)
            self.client.points[0]["payload"].pop(field)
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R10"):
                self.run_restore()

    def test_points_dense_only_sont_comptes_et_declares(self):
        self.client.points[0]["vector"].pop("sparse")
        result = self.run_restore()
        self.assertEqual(result["dense_only"], 1)

    def test_empreinte_logique_ne_prouve_pas_les_vecteurs(self):
        self.client.points[0]["vector"]["dense"] = [0.0] * 1024
        result = self.run_restore()
        self.assertEqual(result["verdict"], "PASS")  # payload intact, vector tampered
        self.assertIs(result["vector_identity_verified"], False)

    def test_empreinte_logique_inconnue_rend_unknown_pas_pass(self):
        with self.assertRaisesRegex(restore.RestoreBlocked, "G-R11.*UNKNOWN"):
            self.run_restore(expected_digest=None)
        self.assertFalse(any(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls),
                         "une preuve absente ne doit créer aucune collection")
        self.client.calls.clear()
        with self.assertRaisesRegex(restore.RestoreBlocked, "G-R11"):
            self.run_restore(expected_digest="f" * 64)
        self.assertFalse(any(isinstance(c, tuple) and c[0] == "upload" for c in self.client.calls),
                         "une empreinte logique contradictoire doit être refusée avant mutation")

    def test_restauration_partielle_n_est_jamais_rejouee(self):
        self.client.upload_error = RuntimeError("network lost after creation")
        with self.assertRaisesRegex(restore.RestoreBlocked, "G-R5.*pendant"):
            self.run_restore()
        self.assertEqual(len([c for c in self.client.calls if isinstance(c, tuple) and c[0] == "upload"]), 1)
        self.assertFalse(any(c in ("delete", "remove") for c in self.client.calls))

    def test_acces_prive_refuse_pour_autre_utilisateur_meme_tenant(self):
        intruder = AuthorizationContext("tenant-a", "intruder", (), 0)
        verdict = self.run_restore(forged=intruder)
        self.assertEqual(verdict["verdict"], "PASS")
        with patch.object(restore, "build_qdrant_filter", side_effect=lambda ctx: {
            "must": [{"key": "tenant_id", "match": {"value": ctx.tenant_id}}]}):
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R12"):
                self.run_restore(forged=intruder)

    def test_un_commentaire_utilisateur_ne_masque_pas_un_filtre_tenant_seul(self):
        intruder = AuthorizationContext("tenant-a", "intruder", (), 0)
        with patch.object(restore, "build_qdrant_filter", side_effect=lambda ctx: {
            "must": [{"key": "tenant_id", "match": {"value": ctx.tenant_id}}],
            "comment": ctx.user_id,
        }):
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R12"):
                self.run_restore(forged=intruder)

    def test_operateur_de_filtre_non_pris_en_charge_ne_simule_pas_un_refus_acl(self):
        intruder = AuthorizationContext("tenant-a", "intruder", (), 0)
        original = restore.build_qdrant_filter
        def filter_with_unsupported_should(ctx):
            if ctx.user_id == "intruder":
                return {"must": [{"should": [{"key": "tenant_id",
                                              "match": {"value": ctx.tenant_id}}]}]}
            return original(ctx)
        with patch.object(restore, "build_qdrant_filter", side_effect=filter_with_unsupported_should):
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R12"):
                self.run_restore(forged=intruder)

    def test_operandes_acl_invalides_ne_sont_pas_pris_pour_un_refus(self):
        intruder = AuthorizationContext("tenant-a", "intruder", (), 0)
        owner_filter = restore.build_qdrant_filter
        invalid_filters = (
            {"must": [{"key": "tenant_id", "match": {"any": "tenant-a"}}]},
            {"must": [{"key": "classification", "range": {"lte": "0"}}]},
            {"must": [{"key": "tenant_id", "match": {"any": []}}]},
            {"must": [], "min_should": {"conditions": [], "min_count": 1}},
            {"must": [], "min_should": {"conditions": [
                {"key": "owner_id", "match": {"value": "intruder"}}], "min_count": 2}},
        )
        for invalid in invalid_filters:
            with self.subTest(invalid=invalid), patch.object(
                    restore, "build_qdrant_filter",
                    side_effect=lambda ctx: invalid if ctx.user_id == "intruder" else owner_filter(ctx)):
                with self.assertRaisesRegex(restore.RestoreBlocked, "G-R12"):
                    self.run_restore(forged=intruder)

    def test_arret_de_session_reste_possible_sans_gpu_et_nomme_les_instances_incertaines(self):
        from scripts import g1_qdrant_session as session
        with patch.object(session, "main", return_value=1) as stop:
            with self.assertRaisesRegex(restore.RestoreBlocked, "G-R3.*arrêt incertain.*main.*audit"):
                restore.stop_session(Path(self.tmp.name))
            stop.assert_called_once_with(["g1_qdrant_session.py", "stop", self.tmp.name])

    def test_erreur_de_demarrage_apres_enregistrement_tente_arret(self):
        from scripts import g1_qdrant_session as session
        root = Path(self.tmp.name) / "session-neuve"
        chunks = Path(self.tmp.name) / "chunks.json"
        chunks.write_text("[]")
        probe = Path(self.tmp.name) / "probe.json"
        probe.write_text("{}")
        args = ["--snapshot", str(self.snapshot), "--sha256", self.sha,
                "--archive", str(self.snapshot), "--architecture", "x86_64-unknown-linux-musl",
                "--workdir", str(root), "--target", "synthetic_restored", "--original", "synthetic_source",
                "--producer-chunks", str(chunks), "--logical-sha256", self.digest,
                "--probe", str(probe)]
        def registered_then_refused(workdir, name, binary):
            state = workdir / "rag-g1-session" / "main.json"
            state.parent.mkdir(parents=True)
            state.write_text('{"pid": 9999}')  # simulated readable state, no real PID
            raise ValueError("identity recorded but fsync failed")
        with patch.object(restore, "check_file"), \
             patch.object(restore, "verify_archive", return_value=Path("/bin/true")), \
             patch.object(session, "start_server", side_effect=registered_then_refused), \
             patch.object(session, "main", return_value=0) as stop:
            self.assertEqual(restore.main(args), 1)
        stop.assert_called_once_with(["g1_qdrant_session.py", "stop", str(root)])
        self.assertTrue((root / "rag-g1-session" / "main.json").exists())

    def test_banc_refuse_sans_effacer_le_stockage_d_un_demarrage_incertain(self):
        from scripts import integration_g1_qdrant_restore as integration
        from scripts import g1_qdrant_session as session
        base = Path(self.tmp.name) / "integration"
        base.mkdir()
        def registered_then_refused(workdir, name, binary):
            state = workdir / "rag-g1-session" / "main.json"
            state.parent.mkdir(parents=True)
            state.write_text('{"pid": 9999}')
            raise ValueError("identity recorded but fsync failed")
        argv = ["integration_g1_qdrant_restore.py", "--qdrant-binary", "/bin/true",
                "--archive", str(self.snapshot)]
        with patch("sys.argv", argv), \
             patch.object(session, "_proc_net_tcp_readable", return_value=True), \
             patch.object(integration.tempfile, "mkdtemp", return_value=str(base)), \
             patch.object(restore, "verify_archive", return_value=Path("/bin/true")), \
             patch.object(session, "start_server", side_effect=registered_then_refused), \
             patch.object(restore, "stop_session") as stop:
            with self.assertRaisesRegex(ValueError, "fsync failed"):
                integration.main()
        stop.assert_called_once_with(base / "source")
        self.assertTrue((base / "source/rag-g1-session/main.json").exists(),
                        "état incertain conservé pour diagnostic, sans effacement du stockage")


if __name__ == "__main__":
    unittest.main()
