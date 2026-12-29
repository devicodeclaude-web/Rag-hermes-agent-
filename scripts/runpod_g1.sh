#!/usr/bin/env bash
# Session GPU G1 sur pod RunPod A40 — PHASES COURTES, une commande par echange.
#
# Concu pour le terminal web RunPod, ou coller une longue commande est peu
# fiable : chaque phase tient en une ligne. Les phases sont independantes et
# echouent fermees ; aucune ne lance de campagne G1 complete.
#
#   bash scripts/runpod_g1.sh preflight   # materiel, python, arbre git, empreintes
#   bash scripts/runpod_g1.sh qdrant      # serveur Qdrant verifie par hash, loopback
#   bash scripts/runpod_g1.sh deps        # venv retrieval, installation hash-verifiee
#   bash scripts/runpod_g1.sh audit       # essai d'integration Qdrant reel, collection jetable
#   bash scripts/runpod_g1.sh index       # MUTE Qdrant : exige RAG_G1_CONFIRM_INDEX=oui
#   bash scripts/runpod_g1.sh stop        # arret du serveur, purge des caches modeles
#
# La generation (vLLM) et la campagne G1 ne sont PAS dans ce script : elles
# exigent une autorisation distincte et leur propre tranche relue.
# La fraction vLLM par defaut 0.70 ci-dessous ne sert qu'a documenter la
# repartition VRAM retenue pour une session ulterieure, calculee sur les
# 44,42 Gio reellement mesures par le recu A40
# data/results/bge_m3_human_154_execution_receipt.json.
set -euo pipefail

: "${RAG_G1_VLLM_MEMORY_FRACTION:=0.70}"
MANIFEST_PATH="manifests/gpu/g1-human-154.json"
QDRANT_URL="https://github.com/qdrant/qdrant/releases/download/v1.19.0/qdrant-x86_64-unknown-linux-musl.tar.gz"
QDRANT_SHA256="9ec667456443463eee390e43cd36988af6b730c6db807b4e39f57c303d0264a3"
WORKDIR="${RAG_G1_WORKDIR:-/workspace}"
PHASES="preflight qdrant deps audit index stop"

usage() {
  echo "usage: bash scripts/runpod_g1.sh <phase>" >&2
  echo "phases disponibles : ${PHASES}" >&2
  echo "  preflight  materiel, python, architecture, arbre git, empreintes" >&2
  echo "  qdrant     telecharge (hash verifie) et demarre Qdrant sur loopback" >&2
  echo "  deps       cree le venv retrieval et installe le lock hash-verifie" >&2
  echo "  audit      essai d'integration sur Qdrant reel, collection jetable" >&2
  echo "  index      ingestion de l'index G1 — MUTE Qdrant, confirmation exigee" >&2
  echo "  stop       arrete le serveur local et purge les caches de modeles" >&2
}

fail() { echo "!! $*" >&2; exit 1; }

require_clone() {
  git rev-parse --show-toplevel >/dev/null 2>&1 \
    || fail "hors d'un clone git : lance ce script depuis la racine du depot"
  cd "$(git rev-parse --show-toplevel)"
  [ -f "$MANIFEST_PATH" ] || fail "manifeste $MANIFEST_PATH introuvable dans ce clone"
}

require_clean_tree() {
  if [ -n "$(git status --porcelain=v1 --untracked-files=all)" ]; then
    git status --porcelain=v1 --untracked-files=all >&2
    fail "arbre git modifie : l'indexeur et le runner refuseront de tourner"
  fi
}

require_online() {
  [ "${RAG_G1_SESSION_NO_NETWORK:-0}" = "1" ] \
    && fail "RAG_G1_SESSION_NO_NETWORK=1 : phase reseau desactivee (contexte de test)"
  return 0
}

python_for_locks() {
  local interpreter
  interpreter="$(command -v python3.12 || command -v python3)"
  case "$("$interpreter" -V 2>&1)" in
    *" 3.12."*) : ;;
    *) fail "Python 3.12 exige par les wheels du lock ; trouve : $("$interpreter" -V 2>&1)" ;;
  esac
  echo "$interpreter"
}

require_hardware() {
  [ "$(uname -m)" = x86_64 ] \
    || fail "architecture $(uname -m) : les wheels CUDA du lock sont x86_64 uniquement"
  local interpreter; interpreter="$(python_for_locks)"
  PYTHONPATH=. "$interpreter" scripts/check_g1_preflight_hardware.py "$MANIFEST_PATH"
}

phase_preflight() {
  require_clone
  echo ">> depot      : $(pwd)"
  echo ">> commit     : $(git rev-parse HEAD)"
  require_clean_tree
  case "$(uname -m)" in
    x86_64) echo ">> architecture: x86_64" ;;
    *) fail "architecture $(uname -m) : les wheels CUDA du lock sont x86_64 uniquement" ;;
  esac
  local interpreter; interpreter="$(python_for_locks)"
  echo ">> python     : $interpreter ($("$interpreter" -V 2>&1))"
  echo ">> manifeste  : $MANIFEST_PATH"
  echo ">> sha256     : $(sha256sum "$MANIFEST_PATH" | cut -d' ' -f1)"
  echo ">> GPU attendu par le manifeste (egalite de chaine exigee par le runner) :"
  "$interpreter" - "$MANIFEST_PATH" <<'PY'
import json, sys
hardware = json.load(open(sys.argv[1]))["hardware"]
print(f"   gpu_model={hardware['gpu_model']} gpu_count={hardware['gpu_count']} "
      f"minimum_vram_gib={hardware['minimum_vram_gib']}")
PY
  # Un simple affichage n'est pas un prévol : absence, mauvais modèle, nombre
  # ou VRAM insuffisante doivent bloquer avant l'étape Qdrant.
  require_hardware
  echo ">> prevol local (aucun appel reseau, aucun modele) :"
  PYTHONPATH=. "$interpreter" scripts/preflight_g1_inputs.py
  echo ">> prevol OK. Phase suivante : bash scripts/runpod_g1.sh qdrant"
}

phase_qdrant() {
  require_clone
  require_hardware
  require_clean_tree
  require_online
  mkdir -p "$WORKDIR"
  local archive="$WORKDIR/qdrant.tar.gz"
  if [ ! -f "$archive" ]; then
    echo ">> telechargement de Qdrant 1.19.0 (x86_64-musl)…"
    curl -fL -o "$archive" "$QDRANT_URL"
  fi
  local observed; observed="$(sha256sum "$archive" | cut -d' ' -f1)"
  [ "$observed" = "$QDRANT_SHA256" ] \
    || fail "empreinte de l'archive Qdrant inattendue : $observed"
  echo ">> empreinte verifiee : $observed"
  mkdir -p "$WORKDIR/qdrant-bin"
  tar -xzf "$archive" -C "$WORKDIR/qdrant-bin"
  "$WORKDIR/qdrant-bin/qdrant" --version
  # Hors du depot : jamais de storage/ ni de log dans l'arbre git.
  ( cd "$WORKDIR" && QDRANT__SERVICE__HOST=127.0.0.1 \
      nohup ./qdrant-bin/qdrant > "$WORKDIR/qdrant.log" 2>&1 & )
  local ready=""
  for _ in $(seq 1 60); do
    if curl --noproxy '*' -fsS http://127.0.0.1:6333/healthz >/dev/null 2>&1; then
      ready=1; break
    fi
    sleep 2
  done
  [ -n "$ready" ] || { tail -n 20 "$WORKDIR/qdrant.log" >&2; fail "Qdrant non pret"; }
  echo ">> healthz : $(curl --noproxy '*' -fsS http://127.0.0.1:6333/healthz)"
  echo ">> collections presentes AVANT toute mutation :"
  curl --noproxy '*' -fsS http://127.0.0.1:6333/collections
  echo
  echo ">> La collection cible du manifeste doit etre ABSENTE ci-dessus."
  echo ">> Phase suivante : bash scripts/runpod_g1.sh deps"
}

phase_deps() {
  require_clone
  require_hardware
  require_clean_tree
  require_online
  local interpreter; interpreter="$(python_for_locks)"
  "$interpreter" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip wheel >/dev/null
  .venv/bin/python -m pip install --require-hashes -r requirements-gpu.lock.txt
  .venv/bin/python -c "import torch; print('>> torch', torch.__version__, 'cuda', torch.version.cuda, 'dispo', torch.cuda.is_available())"
  echo ">> Phase suivante : bash scripts/runpod_g1.sh audit"
}

phase_audit() {
  require_clone
  require_hardware
  require_clean_tree
  require_online
  [ -x .venv/bin/python ] || fail "venv absent : lance d'abord la phase deps"
  echo ">> essai d'integration sur Qdrant reel (collection jetable, port 16333)."
  echo ">> demarrage d'une seconde instance isolee…"
  mkdir -p "$WORKDIR/qdrant-audit"
  ( cd "$WORKDIR/qdrant-audit" && QDRANT__SERVICE__HOST=127.0.0.1 \
      QDRANT__SERVICE__HTTP_PORT=16333 \
      nohup "$WORKDIR/qdrant-bin/qdrant" > "$WORKDIR/qdrant-audit.log" 2>&1 & )
  local ready=""
  for _ in $(seq 1 60); do
    if curl --noproxy '*' -fsS http://127.0.0.1:16333/healthz >/dev/null 2>&1; then
      ready=1; break
    fi
    sleep 2
  done
  [ -n "$ready" ] || { tail -n 20 "$WORKDIR/qdrant-audit.log" >&2; fail "instance d'audit non prete"; }
  PYTHONPATH=. .venv/bin/python scripts/smoke_g1_qdrant.py
  echo ">> audit d'ouverture/cloture et ACL falsifiee : OK sur Qdrant reel."
  echo ">> Phase suivante (MUTE l'index) : RAG_G1_CONFIRM_INDEX=oui bash scripts/runpod_g1.sh index"
}

phase_index() {
  # Verifie AVANT tout le reste : cette phase est la seule qui mute Qdrant et
  # l'indexeur n'a aucun rollback.
  [ "${RAG_G1_CONFIRM_INDEX:-}" = "oui" ] \
    || fail "phase index : relance avec RAG_G1_CONFIRM_INDEX=oui (mutation sans rollback)"
  require_clone
  require_hardware
  require_clean_tree
  require_online
  [ -x .venv/bin/python ] || fail "venv absent : lance d'abord la phase deps"
  export RAG_CODE_REVISION="$(git rev-parse HEAD)"
  export RAG_G1_MANIFEST_SHA256="$(sha256sum "$MANIFEST_PATH" | cut -d' ' -f1)"
  echo ">> revision    : $RAG_CODE_REVISION"
  echo ">> manifeste   : $RAG_G1_MANIFEST_SHA256"
  echo ">> ingestion unique, sans rollback. En cas d'erreur APRES creation :"
  echo ">> ne relance JAMAIS cette phase ; diagnostique en lecture seule."
  PYTHONPATH=. .venv/bin/python scripts/index_g1_runpod.py
  echo ">> Note le RAG_G1_INDEX_SNAPSHOT_SHA256 affiche : c'est l'entree de la"
  echo ">> session de generation, qui exige une autorisation distincte."
}

phase_stop() {
  pkill -f 'qdrant-bin/qdrant' 2>/dev/null || true
  echo ">> serveur(s) Qdrant local arretes (le cas echeant)."
  rm -rf "${HOME}/.cache/rag-hermes/g1-models/g1-"* 2>/dev/null || true
  echo ">> caches de modeles par run purges."
  echo ">> Il reste A FAIRE DANS LA CONSOLE : arreter puis supprimer le pod."
  echo ">> Un pod seulement arrete continue de facturer son volume."
}

main() {
  [ "$#" -eq 1 ] || { usage; exit 2; }
  case "$1" in
    preflight) phase_preflight ;;
    qdrant) phase_qdrant ;;
    deps) phase_deps ;;
    audit) phase_audit ;;
    index) phase_index ;;
    stop) phase_stop ;;
    *) echo "!! phase inconnue : $1" >&2; usage; exit 2 ;;
  esac
}

main "$@"
