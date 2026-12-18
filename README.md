# github-bot — kody-automerge

Demonio en Python que vigila los pull requests abiertos de los repositorios de GitHub y **automergea los PRs que Kody (Kody AI, [kodus.io](https://kodus.io/)) ha revisado sin hallazgos**, con los checks de CI en verde.

Pensado para desplegarse como servicio en un VPS con [Coolify](https://coolify.io/) (o cualquier Docker).

## Cómo decide si un PR está listo

Señales verificadas sobre la instancia self-hosted de Kody (`kody-codereview-completed-*` es un marcador HTML oculto dentro del comentario; los hallazgos llevan el badge `kody code-review` con la severidad):

1. Kody publicó en el PR un comentario de finalización de revisión (contiene `kody-codereview-completed-`). Hay dos variantes: la neutra ("¡Revisión de código completada! 🔥", que puede llevar hallazgos) y la limpia ("¡Grandes noticias! 🎉 No se encontraron problemas", con `KODUS_CLEAN_PATTERN`).
2. La revisión es **posterior al último commit** de la rama del PR (si hay un push nuevo, se espera a que Kody re-revise).
3. **No quedan hallazgos inline activos** de Kody: se ignoran los obsoletos (`position` null), los de otro commit (`commit_id` distinto del head) y, cuando la última revisión de Kody concluyó **limpia**, los de ciclos anteriores (solo bloquean los de esa conclusión en adelante). Con `KODUS_IGNORE_SEVERITIES` se pueden no bloquear severidades concretas (p. ej. `low`).
4. Los checks de CI del último commit están en verde (desactivable con `REQUIRE_CHECKS_PASS=false` para ignorar el CI por completo).

Además el PR no debe ser borrador ni tener conflictos. El merge usa el método configurado (`MERGE_METHOD`) y envía el SHA esperado para evitar mergear sobre un push de carrera.

En instalaciones self-hosted Kody publica como un usuario normal (p. ej. `kody-bot-admin`), no como cuenta `[bot]`; por eso la detección se basa en los marcadores de contenido y `KODUS_AUTHORS` es opcional (sirve para acotar el autor si se desea).

## Configuración

Ver [.env.example](.env.example). Mínimo: `GITHUB_TOKEN` (PAT con permisos de lectura de repos y `pull requests: write`). Con `GITHUB_REPOSITORIES` vacío se vigilan todos los repos visibles por el token (sin forks ni archivados, con permiso push).

## Despliegue en Coolify

1. Crear un proyecto → **New Resource → Docker Compose** apuntando a este repositorio y rama.
2. En **Environment Variables** definir como mínimo `GITHUB_TOKEN` (y opcionalmente el resto según `.env.example`).
3. Arrancar. El servicio expone `/healthz` en el puerto 8080 (usable como healthcheck URL en Coolify).
4. **Recomendado**: arrancar con `DRY_RUN=true` el primer día y revisar los logs (`docker logs` / logs de Coolify) para validar qué PRs se mergearían. Después poner `DRY_RUN=false` y redesplegar.

## Ejecución local

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env  # editar y exportar las variables o usar export directo
set -a; source .env; set +a
python -m bot.main
```

## Pruebas

```bash
pytest
```

## Estructura

- `bot/config.py` — configuración por variables de entorno.
- `bot/github_client.py` — cliente REST de GitHub (paginación, rate limit).
- `bot/kody.py` — detección de revisiones/hallazgos de Kody y decisión de merge (funciones puras).
- `bot/automerge.py` — evaluación de checks y ejecución del merge.
- `bot/main.py` — bucle del demonio (señales SIGTERM/SIGINT, ciclo periódico).
- `bot/health.py` — endpoint `/healthz` para Docker/Coolify.
