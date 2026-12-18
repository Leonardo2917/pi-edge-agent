# Pi Edge Agent

Plantilla lista para producción para correr un servicio de recolección de datos en una Raspberry Pi con Docker. Arranca sola al encender, aguanta cortes de red y de luz sin perder datos, se reinicia si se cuelga y no desgasta la memoria SD.

[English version](README.md)

```mermaid
flowchart LR
  S[Fuentes<br/>métricas del sistema · sensores] -->|cada N s| Q[(Bandeja SQLite<br/>en disco)]
  Q -->|lotes| F[Reenvío<br/>reintentos + espera exponencial]
  F -->|HTTPS POST| B[Tu backend]
  F -.->|rechazo 4xx| D[(Dead letter)]
  W[Watchdog] -. sale si un ciclo se cuelga .-> R[Reinicio de Docker]
  H[/health · /status/]
```

## Para qué sirve

Los equipos en campo fallan de formas aburridas: el WiFi o el 4G se cae una hora, alguien desconecta el equipo, el driver de un sensor se cuelga, los logs llenan la SD. Esta plantilla resuelve todo eso, así el código que agregues solo tiene que leer tu sensor.

| Problema en campo | Cómo lo maneja el agente |
|---|---|
| Se cae la red | Las lecturas se guardan en una bandeja SQLite **antes** de enviarse. Se envían en orden cuando vuelve la conexión. |
| Corte de luz o caída | La bandeja está en disco y sobrevive a reinicios; Docker vuelve a arrancar el agente al encender. |
| Servidor saturado o caído | Espera exponencial con variación aleatoria (2 s → 5 min), para que una flota que vuelve en línea no inunde el servidor. |
| El servidor rechaza un lote (4xx) | El lote pasa a una tabla de dead letter para revisión, en vez de bloquear la cola para siempre. |
| Días sin conexión | La bandeja tiene un tope; se descartan primero las lecturas más viejas, y se cuentan. |
| Un sensor o ciclo se cuelga | Un watchdog termina el proceso y la política de reinicio lo levanta. Un sensor malo nunca detiene a los demás. |
| Desgaste de la SD | Journal WAL con `synchronous=NORMAL`, logs de Docker rotados (3 × 5 MB), sistema de archivos del contenedor de solo lectura. |
| "¿Sí está funcionando?" | `/health` para el healthcheck de Docker, `/status` con tamaño de cola, totales y último error, y logs en JSON. |

## Inicio rápido en una Raspberry Pi

```bash
git clone https://github.com/Leonardo2917/pi-edge-agent.git
cd pi-edge-agent
./scripts/install-pi.sh        # instala Docker si hace falta y arranca el agente
curl localhost:8080/status
```

Sin `ENDPOINT_URL`, las lecturas se imprimen en los logs (`docker compose logs -f agent`). Configúralo en `.env` para enviarlas a tu backend y luego corre `docker compose restart agent`.

## Probarlo en tu computador

Un backend de prueba que falla el 30 % de las veces deja ver los reintentos:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

- http://localhost:8080/status: el agente (cola, enviados, intentos fallidos)
- http://localhost:9000: lo que recibió el backend

Detén el contenedor `receiver` un minuto y vuélvelo a arrancar: la cola crece y luego se vacía en orden.

Sin Docker: `python -m agent` (Python 3.10+, sin dependencias).

## Formato de los datos

El agente envía `POST` con `Authorization: Bearer <API_TOKEN>`:

```json
{
  "device_id": "pi-greenhouse-01",
  "records": [
    {
      "ts": 1766068512.25,
      "source": "system",
      "data": {
        "cpu_temp_c": 48.3, "cpu_pct": 7.5, "load_1m": 0.12,
        "mem_used_pct": 31.2, "disk_used_pct": 22.8,
        "uptime_s": 86400, "throttled": 0
      }
    }
  ]
}
```

Cualquier respuesta `2xx` confirma el lote. `408`, `429`, `5xx` y los errores de red se reintentan. Cualquier otro `4xx` manda el lote a dead letter.

## Agregar tu propio sensor

```python
# agent/sources.py
class MiSensor:
    name = "mi_sensor"

    def read(self) -> dict:
        return {"valor": leer_del_hardware()}

SOURCES["mi_sensor"] = MiSensor
```

Luego configura `SOURCES=system,mi_sensor`.

## Configuración

Todo va por variables de entorno (ver `.env.example`). Si un valor es inválido, el agente no arranca y muestra la lista de todos los problemas. La tabla completa de variables está en el [README en inglés](README.md#configuration).

## Imágenes listas

GitHub Actions corre las pruebas en Python 3.10 y 3.12. En cada push a `main` también publica una imagen multiarquitectura (`amd64`, `arm64`, `armv7`) en `ghcr.io/leonardo2917/pi-edge-agent`. Para usarla en vez de compilar en la Pi, cambia `build: .` por `image: ghcr.io/leonardo2917/pi-edge-agent:main` en `docker-compose.yml`.

## Pruebas

```bash
python -m unittest discover -s tests -t . -v
```

Las pruebas cubren la bandeja (orden, persistencia tras reinicio, tope de tamaño, dead letter), reintentos contra un servidor HTTP real (503 y luego 200, 400, servidor caído), el cálculo de la espera, la validación de la configuración y la lectura de `/proc`.

## Licencia

MIT
