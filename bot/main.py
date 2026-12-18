"""Punto de entrada del demonio: bucle infinito con ciclo de revisión periódico."""

from __future__ import annotations

import logging
import signal
import sys
import threading
from datetime import datetime, timezone

from .automerge import AutoMerger
from .config import Config
from .github_client import GitHubClient, RateLimitedError
from .health import HealthServer

LOG = logging.getLogger("kody-automerge")


def setup_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stdout,
        force=True,
    )


def run_cycle(client: GitHubClient, merger: AutoMerger, cfg: Config) -> int:
    """Un pase completo sobre los repositorios. Devuelve el nº de PRs mergeados."""
    merged_total = 0
    repos = client.list_repositories(cfg.repositories)
    if not repos:
        LOG.warning("El token no ve ningún repositorio con permisos de push; revisa GITHUB_TOKEN/GITHUB_REPOSITORIES.")
        return 0
    LOG.info("Ciclo sobre %d repositorio(s): %s", len(repos), ", ".join(repos))

    for full_name in repos:
        try:
            pulls = list(client.open_pull_requests(full_name))
        except RateLimitedError:
            raise
        except Exception as exc:
            LOG.warning("No se pudieron listar los PRs de %s: %s", full_name, exc)
            continue
        if not pulls:
            LOG.debug("%s: sin PRs abiertos", full_name)
            continue

        for pr_stub in pulls:
            result = merger.process_pull_request(full_name, pr_stub)
            if result.action == "merged":
                merged_total += 1
            LOG.info("%s#%s «%s» -> %s: %s", full_name, result.number, result.title, result.action, result.reason)

    return merged_total


def main() -> int:
    try:
        cfg = Config.from_env()
    except ValueError as exc:
        print(f"Error de configuración: {exc}", file=sys.stderr)
        return 2

    setup_logging(cfg.log_level)
    mode = "DRY-RUN (no se mergeará nada)" if cfg.dry_run else "activo"
    LOG.info(
        "kody-automerge iniciado en modo %s | intervalo=%ds | método=%s | checks=%s",
        mode, cfg.poll_interval_seconds, cfg.merge_method, cfg.require_checks_pass,
    )

    health = HealthServer(cfg.healthcheck_port) if cfg.healthcheck_port > 0 else None
    if health:
        health.start()
        LOG.info("Healthcheck HTTP en el puerto %d (/healthz)", cfg.healthcheck_port)

    client = GitHubClient(cfg.github_token, cfg.github_api_url)
    merger = AutoMerger(client, cfg)

    stop = threading.Event()

    def _handle_signal(signum, _frame) -> None:
        LOG.info("Señal %s recibida: deteniendo tras el ciclo en curso...", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    try:
        login = client.current_user()["login"]
        LOG.info("Autenticado en GitHub como %s", login)
    except Exception as exc:
        LOG.error("No se pudo autenticar con GITHUB_TOKEN: %s", exc)
        if health:
            health.update(status="error", last_error=f"auth: {exc}")
        return 2

    if health:
        health.update(status="running")

    while not stop.is_set():
        started = datetime.now(timezone.utc)
        try:
            merged = run_cycle(client, merger, cfg)
            if health:
                health.update(
                    status="running", cycles_completed=health.snapshot["cycles_completed"] + 1,
                    merged_total=health.snapshot["merged_total"] + merged, last_error=None,
                    cycle=True,
                )
            LOG.info("Ciclo completado en %.1fs: %d PR(s) mergeado(s)", (datetime.now(timezone.utc) - started).total_seconds(), merged)
        except RateLimitedError as exc:
            wait = exc.seconds_to_wait()
            LOG.warning("%s: pausando %.0fs hasta el reset de la cuota", exc, wait)
            if health:
                health.update(last_error=f"rate limit: {exc}")
            stop.wait(max(wait, cfg.poll_interval_seconds))
        except Exception:
            LOG.exception("Ciclo fallido; se reintentará en el siguiente intervalo")
            if health:
                health.update(last_error="ciclo fallido (ver logs)")
        stop.wait(cfg.poll_interval_seconds)

    LOG.info("Demonio detenido limpiamente")
    if health:
        health.update(status="stopping")
        health.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
