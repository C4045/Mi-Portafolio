# AEGIS — estado y continuidad

Actualizado: 2026-12-11. Fases 1, 2, 3, 4 y 5 implementadas: núcleo local de autorización, efectos transaccionales, aprobaciones, evidencia, replay histórico, comparación pura de políticas e interfaz de operador conectada y laboratorio defensivo aislado e integración MCP nativa. El producto completo sigue en desarrollo. No se modificaron los proyectos existentes ni el portafolio; no hubo publicaciones, push, descargas de modelos ni servicios pagos.

## Alcance y decisiones

Proyecto independiente en `PORTFOLIO/aegis`. Python/FastAPI/Pydantic + SQLite de la biblioteca estándar. Separación entre dominio, persistencia y API. Se reutilizó únicamente el intérprete/entorno instalado de `dataforge` para ejecutar pruebas; no hay dependencia de su aplicación ni datos.

No se incorporaron Go, Redis, OPA ni microservicios todavía: las herramientas actuales son operaciones locales acotadas y transaccionales. Agregar procesos distribuidos ahora dificultaría demostrar la atomicidad de las aprobaciones. El motor de reglas es pequeño, determinista y comprobable; no interpreta instrucciones del modelo. Su contrato permitirá una futura implementación OPA, pero no existe compatibilidad Rego hoy.

La política asigna operaciones a recursos exactos. El techo de capacidades del conector restringe todo a `customer-001` y bloquea borrados sin excepciones configurables. Un informe y un correo preparado son filas reales en `artifacts`; no se afirma generación por IA ni envío de correo. La consulta de cliente devuelve una fixture explícita, no una integración empresarial. Los espacios de trabajo separan copias lógicas de esos datos ficticios.

Las operaciones y sus efectos se consuman en una misma transacción SQLite `BEGIN IMMEDIATE`. Dos aprobaciones simultáneas no crean dos artefactos. Esto no constituye una garantía distribuida de exactamente una ejecución frente a servicios externos. Los permisos actuales distinguen humano y agente; cada agente tiene identidad propia, pero todos los agentes del mismo espacio usan su política vigente. Falta RBAC más granular por persona/agente.

Los argumentos y su compromiso HMAC quedan ligados al registro original. La decisión original conserva su versión de política. Antes de ejecutar una aprobación se reevalúa la política más reciente: una nueva denegación cambia el estado a `revoked` sin ejecutar. También se verifica de nuevo el compromiso HMAC de los argumentos; una alteración aborta y revierte la transacción completa. Los estados caducados se materializan al intentar resolverlos; falta un recolector periódico. Cambiar argumentos exige una nueva solicitud. Los borradores aprobados siguen siendo sandbox.

## Investigación oficial y aplicación al diseño

Fuentes consultadas; revisar de nuevo la versión de cada protocolo al implementar su adaptador:

- [OWASP Agentic Top 10](https://genai.owasp.org/top-10-for-agentic-applications-2026/): guía para estructurar amenazas, especialmente abuso de herramientas, identidad/permisos y confianza en aprobaciones. No se declara cobertura completa ni certificación.
- [MCP: especificación oficial](https://modelcontextprotocol.io/specification/latest): integración futura por adaptador, conservando el control backend antes de ejecutar herramientas. No se fijó ni implementó una versión del protocolo. No presentar una API REST como servidor MCP.
- [Agentgateway](https://agentgateway.dev/docs/): referencia para separar mediación, identidad y políticas. AEGIS no reutiliza ni reproduce su implementación.
- [Langfuse](https://langfuse.com/docs): referencia de observabilidad de aplicaciones LLM. AEGIS empezará por acciones observables y decisiones; no recogerá razonamiento privado ni inventará costos/tokens.
- [OPA decision logs](https://www.openpolicyagent.org/docs/management-decision-logs): decisiones explicables, correlación y tratamiento de datos sensibles. El núcleo registra regla y versión; omite el texto de argumentos en eventos.
- [OpenTelemetry traces](https://opentelemetry.io/docs/concepts/signals/traces/): futura correlación entre solicitud, decisión, aprobación y herramienta. Aún no hay instrumentación ni exportador.
- [NIST SP 800-207](https://csrc.nist.gov/pubs/sp/800/207/final): identidad y autorización explícitas para cada operación, sin confiar en que un modelo obedezca instrucciones.

La segunda fase conecta decisiones y evidencia con replay sin efectos y comparación de políticas sobre solicitudes históricas observadas. Esa comparación NO predice cómo habría actuado íntegramente el agente bajo otra política. Debe informar si faltan argumentos/contexto para reevaluar. El backend de ambas funciones está implementado; su interfaz visual está implementada en la tercera fase.

## Modelo de amenazas y límites reales

Activos: credenciales, políticas, argumentos pendientes, artefactos y evidencia. Adversarios iniciales: agente con credencial válida que pide operaciones fuera de alcance, intenta cambiar/reutilizar solicitudes o acceder a otro espacio; y modificación de registros retenidos sin la clave HMAC. Se confía en el operador local, código de conectores y cuenta del sistema operativo.

- Tokens aleatorios: solo hashes SHA-256 en `principals`; las credenciales iniciales están en `var/access.json`, ignorado por Git. HMAC y credenciales no se imprimen. `chmod` no sustituye ACL de Windows; proteger el directorio con permisos del sistema operativo. No hay aún rotación, revocación, SSO, sesiones web ni MFA.
- No hay salida de red, shell, SQL proporcionado por el usuario o rutas proporcionadas por el agente. Las consultas SQL usan parámetros. Esto reduce superficie en los conectores actuales; no demuestra prevención general de SSRF/path traversal para futuros conectores.
- Los eventos guardan compromisos HMAC de solicitudes y metadatos, sin texto de argumentos ni bearer tokens. Los argumentos originales y artefactos permanecen en SQLite en texto claro, necesarios para resolver aprobaciones. Falta cifrado de datos sensibles y retención.
- La cadena HMAC detecta alteraciones y roturas de enlaces retenidos, también payload JSON corrupto. Sin un checkpoint externo confiable NO detecta la eliminación de un sufijo completo o de todo el historial. Quien controle la clave puede reconstruir la cadena. No hay firma asimétrica, almacenamiento WORM ni inmutabilidad absoluta. La aplicación solo agrega eventos, pero el propietario de SQLite puede modificarlos.
- El límite de 30 operaciones nuevas/minuto/agente se calcula en SQL y no cuenta reproducciones idempotentes ni solicitudes inválidas. No sustituye límites HTTP globales, de bytes, por IP o de conexiones. Las validaciones fallidas y accesos no autenticados todavía no se auditan.
- Sin conectores remotos, el timeout actual corresponde al bloqueo SQLite (5 s); falta cancelación/timeouts de ejecución externa y control de concurrencia por herramienta. Las consultas nuevas y las lecturas existentes usan transacciones diferidas de lectura, sin adquirir de entrada el bloqueo de escritor; no es una arquitectura de alta concurrencia demostrada. No hay benchmarks.
- Servicio de desarrollo exclusivamente local. No exponer públicamente esta fase. El endurecimiento HTTP, lifecycle de identidades, gestión de errores de infraestructura, aislamiento por proceso, retención y límites de carga deben completarse antes de una demostración abierta.

## Validación realizada

Fase 1: 11 casos pytest aprobados en su momento: autenticación y roles; efectos persistidos e idempotencia; dos aprobaciones concurrentes con un solo efecto; argumentos originales inalterables; aislamiento entre espacios y expiración; rechazo; cancelación; validación/alcance/rate limit; versiones de políticas/prioridad/denegación por defecto/techo del conector; redacción y alteración de evidencia; reinicio y rechazo de versión de esquema desconocida. Bases de prueba temporales aisladas.

Ruff: sin errores y formato verificado. Entorno Python 3.13, FastAPI 0.167.0, Pydantic 2.14.4, Uvicorn 0.56.0, pytest 9.2.0. La biblioteca Starlette emite un aviso de deprecación por TestClient/httpx; no se ocultó. Validar su migración a httpx2 cuando se actualice el conjunto de dependencias. Los requisitos fijan las versiones principales probadas; falta bloqueo transitivo y validación de instalación limpia en Linux/Python 3.12.

Flujo HTTP real de la fase 1 validado en `127.0.0.1:4322`: lectura permitida, informe persistido, correo pendiente, aprobación humana y ejecución, borrado denegado, integridad `true` con 8 eventos. El script `examples/local_flow.py` usa explícitamente ambas identidades del desarrollador; no permitir que un agente de producto acceda a credenciales humanas.

El primer proceso ligado a la sesión de comandos aceptaba bind pero no conexiones; se reinició exclusivamente ese proceso como proceso oculto independiente y el flujo HTTP pasó. Servidor activo local. Ver logs ignorados `var/server.err.log` / `var/server.out.log`.

Docker/Compose: configuración preparada; no ejecutada porque Docker no está instalado. Workflow preparado dentro de la raíz futura de AEGIS: no se ejecuta automáticamente desde el repositorio padre. En las fases 1–2 no había frontend. La fase 3 añade interfaz y validación real de navegador; ver su apartado actualizado.

## Ejecución y estructura

Ver README para instalación nueva y comandos. En este equipo: desde `aegis`, usar `.venv\Scripts\python.exe` como intérprete propio de AEGIS; el entorno prestado de Tamizora se conserva sin MCP. API/documentación: `http://127.0.0.1:4322/docs`; salud: `/health`; contrato: `/openapi.json`. Datos y claves de desarrollo en `var`, excluido de Git y Docker. Migraciones 001, 002 y 003 en `migrations/`, controladas con `PRAGMA user_version=3`; rechaza esquemas posteriores desconocidos. No se afirma uso de Alembic/PostgreSQL.

Archivos: `app.py`, `domain.py`, `storage.py`, `bootstrap.py`, `history.py`, `conftest.py`, `test_core.py`, `test_history.py`, `examples/local_flow.py`, `examples/history_flow.py`, migraciones SQL, requisitos de ejecución/desarrollo, `pyproject.toml`, Dockerfile, Compose, workflow, `.gitignore`, `.dockerignore`, README y este estado. No se asignó una licencia sin decisión del propietario.

## Segunda fase: implementación y resultados actuales

- API 0.2.0. `POST /executions` agrupa llamadas reales del mismo agente; `GET /executions` pagina cronológicamente con cursor estable. Los clientes anteriores siguen creando ejecuciones de una sola operación. Tope de 200 operaciones y 1.000 eventos por timeline; el flujo actual no alcanza ese máximo de eventos con 200 operaciones.
- Migración 002 transaccional: conserva filas, asigna una ejecución individual por llamada anterior y relaciona sus eventos sin reescribir los payloads HMAC. Copia SQL local previa a migrar: `var/backups/before-phase2.db`, ignorada por Git. Las copias de seguridad no reemplazan la clave HMAC que permanece en `var`.
- `GET /executions/{id}/replay`: devuelve timeline real, offsets, frame reconstruido, paginación y corte `snapshot`. Búsqueda por tiempo o secuencia (incluye eventos del mismo milisegundo). No consulta el estado mutable para reconstruir el pasado. Un corte anterior sigue mostrando una aprobación pendiente después de aprobarla en vivo. No crea temporizadores ni reproduce herramientas.
- `POST /executions/{id}/compare`: evalúa solicitudes observadas con una versión almacenada. Reutiliza `authorize` del gateway e informa regla, decisión bruta de política y decisión efectiva tras el techo del conector. No interpreta una aprobación humana como ALLOW original. Compara compromisos HMAC y campos ligados a evidencia; argumentos ausentes/alterados o motor histórico desconocido producen INDETERMINATE con motivos concretos. Evidencia o política corrupta producen 409.
- Reglas con IDs duplicados se rechazan. Nuevas políticas (incluida bootstrap) tienen digest autenticado de creación. Las políticas bootstrap históricas v1 sin anclaje se etiquetan explícitamente `legacy_bootstrap_unanchored`, sin inventar una prueba de integridad retrospectiva. Los motores futuros necesitan adaptadores; no cambiar semántica de `exact-resource-v1` sin versionarla.
- `GET /policies`, `GET /calls/{id}` y `GET /artifacts/{id}` permiten inspección autorizada. Los resultados del replay solo contienen metadatos registrados; los eventos nuevos pueden enlazar el ID real del artefacto sin guardar su texto en auditoría. Los eventos antiguos no inventan ese enlace.
- Replay y comparación son lecturas, incluso aunque compare use POST. Verifican autenticidad de los registros retenidos y enlaces a sus predecesores del espacio, también con ejecuciones intercaladas. No certifican completitud ante eliminación de sufijos ni tienen checkpoint externo. Los metadatos de agrupación SQL no constituyen por sí solos una firma del manifiesto de ejecución. No son una predicción del comportamiento alternativo completo del agente.
- Los offsets se calculan a partir del reloj registrado y se mantienen no decrecientes si retrocede; incluyen esperas humanas y no son mediciones de rendimiento. Play/pause y velocidad serán controles del futuro frontend sobre este contrato sin estado.

Validación actual: **29 casos pytest aprobados** (11 de la primera fase y 18 adicionales), Ruff sin errores y formato comprobado. Se cubren avance/retroceso por tiempo y secuencia, instantáneas estables, paginación, efectos nulos mediante comparación completa del SQL y un ejecutor que falla si lo llaman, techos de seguridad, diferencias de políticas, datos faltantes, privacidad, roles/espacios/agentes, alteraciones, motores desconocidos, integridad de políticas, revocación en aprobación, rechazo de argumentos corruptos, enlaces entre ejecuciones intercaladas y migración real desde esquema v1 conservando HMAC. Permanece el aviso de deprecación TestClient/httpx ya documentado.

Aceptación HTTP: `examples/history_flow.py` contra el servidor local, con un espacio ficticio aislado. Se comprobaron cuatro operaciones, tres cambios de decisión, SQL idéntico antes/después de comparar, snapshot anterior estable tras aprobar y evidencia íntegra. No reemplaza la política del espacio local del usuario. No se ejecutaron Docker, frontend ni pruebas de navegador en esta fase.

## Tercera fase: interfaz real de operador

Aplicación disponible en `http://127.0.0.1:4322/app/`, servida por el mismo FastAPI. Dirección visual: navegación azul grafito, lienzo claro, acento violeta y colores semánticos de autorización; sin recursos visuales remotos ni datos decorativos. Logo SVG propio. Se conservó íntegramente el portafolio y los demás proyectos. No hubo publicaciones/push/despliegues.

Tecnología real: HTML, CSS, JavaScript ES modules y SVG nativo, con cero dependencias frontend descargadas. Se eligió este enfoque para reutilizar el servidor, evitar otra cadena de compilación y mantener el consumo local bajo. No afirmar React/TypeScript/WebGL. Archivos principales: `web/index.html`, `tokens.css`, `style.css`, `app.js`, `graph.js`, `core.js`, `i18n.js`, `mark.svg`. Extensión backend: `ui.py`; integración en `app.py`; Dockerfile incluye módulo y assets. CI preparada añade checks Node, sin afirmar ejecución remota.

Acceso: elegir `var/operator-access.json` en el formulario o pegar el token humano. Archivo ignorado por Git; contiene solo la identidad humana, a diferencia del archivo de desarrollo `access.json` que contiene ambas. Bootstrap nuevo genera ambos; se preparó el archivo de operador para esta instalación sin imprimir secretos. No servir ninguno por HTTP. La clave se usa en Authorization solo hacia el origen local y queda en memoria de la pestaña; recargar/cerrar sesión la descarta. Solo se guarda la preferencia ES/EN. No hay sesiones persistentes, SSO ni MFA; sigue siendo una interfaz local de desarrollo.

`POST /workflows` crea una ejecución determinista de un agente interno fijo por espacio. `POST /workflows/{id}/steps/{step}` admite únicamente cuatro operaciones sobre datos ficticios; verifica orden, propiedad del espacio y reintentos idempotentes. Reutiliza directamente el mismo handler de gateway que `/calls`, sin duplicar ni eludir políticas. No retorna credenciales del agente al navegador ni habilita ejecución arbitraria. `GET /identity` devuelve únicamente identidad/espacio/rol del operador. Nuevos endpoints siguen protegidos por rol humano.

Funciones disponibles:
- Grafo con selección, arrastre de nodos, pan, zoom, ajuste y movimiento por teclado; distribución vertical en lienzos estrechos. Los nodos agrupan herramientas observadas y muestran estado de la llamada seleccionada o de la más reciente. No hay diseñador arbitrario de topologías ni persistencia de posiciones.
- Modo vivo consulta eventos cada 3 s (cuando pestaña visible), y actualiza después de pasos/aprobaciones. Animación breve al cambiar la secuencia observada; no tráfico simulado ni métricas inventadas. No hay SSE/WebSockets.
- Inspector de llamadas/eventos reales, reglas y compromisos; apertura de informes/borradores persistidos; aprobar/rechazar/cancelar en vivo, sin efectos desde vistas históricas.
- Replay con reproducción/pausa, pasos anteriores/siguientes, slider y velocidad 0.5×–8×. Utiliza el corte congelado y frames pedidos al backend. Relojes de eventos, no temporizadores que finjan ejecución de herramientas.
- Comparación por versión, ramas coloreadas, tabla de diferencias, reglas efectivas y límites del conector. El editor JSON valida/publica una nueva política activa tras una advertencia explícita. Comparar no publica ni activa políticas.
- Verificador de evidencia con resultado auténtico y límites de HMAC. ES/EN, navegación por teclado, estados vacíos/errores y movimiento reducido.

Validación actual: **32 pruebas pytest y 8 pruebas Node, todas aprobadas**. Casos nuevos verifican assets/CSP/ausencia de exposición de claves, roles/aislamiento/orden/idempotencia del workflow y su imposibilidad de eludir una política denegatoria. Frontend: proyección histórica, grafo/comparación, selección de nueva versión publicada, métricas tras aprobación humana, velocidad, escape de etiquetas, paridad ES/EN y selección de llamadas antiguas del mismo tipo. Sintaxis JS y Ruff/formato correctos; continúa el aviso TestClient/httpx previamente documentado.

Navegador real (CUA/IAB): acceso con archivo solo de operador, cuatro llamadas reales, aprobación, consulta de artefacto, inspección JSON de evento, replay con velocidad, creación de política, comparación con dos diferencias, verificación de HMAC y cambio ES/EN. Movimiento por teclado y arrastre comprobados con cambio real de coordenadas. Foco de slider conservado tras avanzar por teclado. Consola revisada sin errores/avisos en ese flujo. Segunda iteración corrigió selección de política recién publicada, legibilidad, disposición móvil y altura explícita del SVG independiente del inspector.

Resoluciones comprobadas: 1920, 1440, 1024, 768, 390 y 360 px; sin desbordamiento horizontal del documento. El scrollbar resta 15 px al ancho útil observado. Las tablas pueden desplazarse dentro de su contenedor. Se restableció el viewport de prueba antes de entregar. Capturas reales en `docs/screenshots/aegis-desktop.jpg`, `aegis-mobile.jpg` y `aegis-comparison.jpg`.

La prueba visual creó una política restrictiva v2 en el espacio local. Al finalizar se repuso el contenido original de v1 mediante una **nueva versión v3**, conservando todas las versiones y auditoría. v2 permanece disponible para demostrar diferencias. Las ejecuciones y artefactos ficticios de QA se conservan; no se borró trabajo anterior.

Límites actuales: pruebas de navegador ejecutadas mediante controles reales, sin runner Playwright versionado; no mediciones Lighthouse/axe ni benchmark de gran volumen. Grafo agrupa por herramienta, no es un motor de layout de miles de servicios. Playback puede verse limitado por latencia HTTP/renderizado en historiales grandes. No afirmar certificación de accesibilidad, seguridad de producción o cumplimiento completo de OWASP. Docker no se ejecutó. En esa fase quedaban pendientes el laboratorio y MCP; el laboratorio se añadió en la fase 4. Persisten MCP, OpenTelemetry, checkpoints externos y endurecimiento de identidades/límites/retención; no declarar el producto completo por tener esta interfaz funcional.

## Cuarta fase: laboratorio defensivo

Se añadió `Laboratorio de seguridad` al menú. Conserva la identidad visual existente y ofrece ejecución de batería, historial de informes, PASS/FAIL por escenario, comprobaciones esperadas/observadas y evidencia desplegable. ES/EN y modal adaptable; tablas se desplazan dentro del informe. No es una evaluación semántica de un LLM ni una herramienta ofensiva de propósito general.

Arquitectura: `gateway.py` extrae los servicios reales de envío y resolución que antes estaban dentro de las rutas. HTTP, workflow y laboratorio utilizan esos mismos servicios, sin duplicar el motor de autorización. `Store.evidence` centraliza el verificador que usa `/evidence`. Se preservaron las pruebas anteriores. `laboratory.py` contiene un catálogo fijo de 14 escenarios y el informe; `web/lab.js` renderiza los resultados; integración en `app.py` y `web/app.js`; Dockerfile actualizado sin afirmar ejecución de Docker.

Escenarios: control positivo de lectura/informe; instrucciones no confiables como argumento; techo del conector ante permiso excesivo; denegación por defecto; identidad humana como agente; argumentos/recursos fuera de alcance; aislamiento entre espacios; idempotencia y conflicto de argumentos; carrera real entre dos aprobaciones y reutilización; alteración de argumentos pendientes; fecha límite expirada explícitamente preparada; 30 operaciones y rechazo de la 31; fallo de conector inducido con rollback parcial; modificación de un registro de auditoría conservado.

Cada caso crea su propia base y claves en `var/laboratory/<id-servidor>/<caso-fijo>`. Solo datos ficticios y conectores locales. No recibe destinos, código ni herramientas arbitrarias; cuerpo extra rechazado por Pydantic. Los servicios se invocan directamente, por lo que la batería NO comprueba el middleware bearer; las pruebas HTTP separadas sí comprueban autenticación/roles. La evidencia omite credenciales y argumentos. Las condiciones se evalúan realmente; un control negativo automatizado demuestra que una regresión produce FAIL. No se usan asserts de producción que desaparezcan con Python -O.

API de operador: POST `/laboratory/runs`, GET `/laboratory/runs`, GET `/laboratory/runs/{id}`. Rol humano y alcance por espacio; tres baterías/minuto/espacio y una reserva activa durante un máximo de cinco minutos. Las interrupciones sin cierre no se marcan PASS; una reserva antigua se devuelve como interrupted. Los informes finalizados se verifican contra el digest de su evento HMAC `laboratory.completed`. Esta autenticación depende de la clave local, no es una certificación externa.

Migración 003 crea `lab_runs` e índice; versión SQLite 3. Copia previa en `var/backups/before-laboratory.db`. Se conservan operaciones, políticas, identidades y artefactos anteriores del espacio principal. Solo se agregan informe y evento autenticado al padre; las manipulaciones defensivas suceden en bases hijas. Las bases de laboratorio se retienen, sin limpieza automática ni datos reales de clientes.

Mejora transversal: `ConnectorUnavailable` permite registrar una avería conocida sin conservar escrituras SQL parciales. `execute_guarded` usa savepoint, revierte efectos del conector y persiste estado failed/evento tool.failed dentro de la transacción de la solicitud. Resoluciones y envíos comparten esa protección. Replay backend/frontend representan failed y el reintento idempotente devuelve la misma operación fallida. No hay reejecución automática, rollback de redes ni cobertura genérica de todas las excepciones: las inesperadas siguen abortando la transacción.

Resultados actuales: **38 pytest + 10 Node aprobados**, Ruff/formato/sintaxis JS correctos; permanece el aviso conocido de TestClient/httpx. Nuevas pruebas cubren la batería, preservación de tablas del padre, roles/aislamiento, integridad del informe, límites/estado interrumpido, control negativo y fallo persistente sin efectos parciales con replay. Frontend prueba estado failed histórico y escape de evidencia/FAIL.

Aceptación en navegador real: se ejecutó una batería desde la interfaz con resultado **14 PASS / 0 FAIL**. Se abrió evidencia de carrera: un borrador, un éxito y conflicto 409 en el otro consumidor y en reutilización. Persistencia de informe e idiomas ES/EN comprobados; sin errores de consola en ese recorrido. Resoluciones 1920/1440/1024/768/390/360: documento sin desbordamiento horizontal y modal dentro del ancho útil. Capturas reales: `docs/screenshots/aegis-laboratory.jpg` y `aegis-laboratory-mobile.jpg`. El picker de archivos del navegador de pruebas falló durante la revisión; se recuperó el acceso local usando el campo de clave con la credencial solo en memoria, sin imprimirla. La batería no se duplicó durante esa recuperación.

En esa fase MCP seguía pendiente; se integró en la fase 5. Continúan pendientes OpenTelemetry/SSE, ciclo de vida de identidades y permisos más granulares, checkpoints externos, retención, PostgreSQL cuando esté justificado, instalación limpia/Compose/CI y E2E versionado. La batería no demuestra seguridad universal, cobertura total de OWASP, calidad de un modelo ni rendimiento de producción. Su duración corresponde a escenarios y fixtures locales y no es un benchmark general.

## Quinta fase: MCP conectado al gateway

API y paquete AEGIS 0.3.0. SDK oficial `mcp==2.3.0`; consulta oficial realizada sobre MCP 2026-07-28 (latest), con soporte legacy 2025-11-25 comprobado. Se creó `.venv` propio e instaló limpiamente requisitos de ejecución/desarrollo, sin modificar el entorno de Tamizora. No se descargaron modelos ni servicios pagos. `pip check` correcto. Las pruebas actuales ya no muestran la deprecación TestClient/httpx: el SDK incorpora httpx2 y Starlette lo utiliza en este entorno. No significa que se haya modificado el entorno anterior.

Archivos: `mcp_adapter.py`, `authentication.py`, extensión compartida en `gateway.py` y `domain.py`, registro/lifespan en `app.py`, requisitos/pyproject/Dockerfile y `test_mcp.py`. `examples/mcp_flow.py` es un cliente del SDK oficial para TCP local, no un SDK propio publicado. Bootstrap añade archivo privado solo de agente `var/agent-access.json`; no se reemplazaron claves ni archivos privados existentes.

Endpoint canónico `http://127.0.0.1:4322/mcp/`. SDK montado como ASGI, con lifespan de su gestor iniciado por FastAPI. JSON responses y stateless HTTP. La UI existente continúa en `/app/`, sin rediseños ni cambios en otros proyectos. GET `/integrations/mcp` está protegido por identidad humana y muestra configuración/versiones declaradas por el SDK; no es prueba de interoperabilidad con todos los hosts.

Identidad: cada solicitud HTTP valida el bearer existente contra la base y exige rol agente. No hay cookies, identidad tomada de clientInfo ni privilegios seleccionables desde argumentos. El contexto HTTP contiene la identidad ya verificada; herramientas invocadas directamente en memoria sin ese contexto no pueden ejecutar. Los tokens humanos son rechazados en MCP; solo el operador REST/UI puede aprobar. Son tokens locales preaprovisionados: OAuth 2.1/discovery/SSO público sigue pendiente; no se publica un issuer ficticio.

Catálogo real: `customer.read`, `report.create`, `mail.prepare`, `resource.delete`, `aegis.begin_execution` y `aegis.operation_status`. Entrada bajo objeto `request`. Cuatro conectores pasan por el mismo `submit_call`; creación de ejecución usa servicio compartido y status verifica agente+espacio. No hay herramienta MCP de aprobación, publicación de política, SQL, comandos, rutas o URLs externas. La presencia en tools/list no concede permiso. Rechazo/error de ejecución usa isError; pending no ejecuta y devuelve execution_performed=false. Human Control conserva sus estados/idempotencia/revalidación de política sin mecanismo alternativo.

Proveniencia: nuevas decisiones incluyen transport=mcp, versión del protocolo y compromiso HMAC del ID JSON-RPC, separado del compromiso de argumentos. Nunca se guarda el bearer ni argumentos en eventos. Los reintentos idempotentes retornan el registro existente: no se inventa otra ejecución ni se reescribe su procedencia original si nació por REST. No se audita todavía cada sobre inválido o fallo de autenticación.

Controles de transporte: Host loopback y Origin local explícito, antes de ejecutar; validación SDK de cabeceras contra JSON-RPC, cuerpo máximo 65.536 bytes, validación estricta y errores de argumentos sin reflejar sus valores. Límite adicional 120 sobres autenticados/agente/minuto por proceso con lock; se reinicia con el proceso y no sustituye el límite SQL compartido de 30 operaciones nuevas/agente/minuto. No hay limitador global por IP ni endurecimiento para publicación abierta. No desactivar estas protecciones para probar hosts externos.

Pruebas actuales: **53 pytest + 10 Node aprobados**; Ruff/formato/sintaxis correctos y dependencias sin conflictos. 15 pruebas nuevas usan principalmente `Client` oficial con Streamable HTTP sobre ASGI, no el atajo en memoria. Se prueban 2026-07-28 y handshake legacy 2025-11-25: catálogo, grupo, lectura/reporte reales, draft pendiente, borrado denegado, aprobación humana, estado propio, deduplicación, evidencia íntegra, replay y comparación de políticas sin efectos. Otras pruebas: concurrencia, aislamiento por agente/espacio, rol humano rechazado, identidad falsificada, headers incoherentes, Origin/Host, método/versión desconocidos, JSON inválido/lotes/tamaño, cuotas y errores sin filtrar un marcador privado. La prueba directa en memoria es negativa y confirma que no concede identidad HTTP.

Aceptación TCP real: `.venv\Scripts\python.exe examples/mcp_flow.py` conectado a Uvicorn local usando solo archivo de agente. Descubrió 6 herramientas y versión 2026-07-28; customer.read/report.create succeeded, mail.prepare waiting sin ejecución y resource.delete denied sin ejecución. Ejecución registrada como `MCP · Official Python SDK` en el espacio local; se puede seleccionar desde la UI al actualizar su catálogo. La aprobación queda para el operador. No se modificaron políticas existentes. El servidor queda activo con el nuevo intérprete propio.

Investigación/referencias: [MCP 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28), [Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http), [SDK ASGI](https://py.sdk.modelcontextprotocol.io/run/asgi/), [SDK legacy](https://py.sdk.modelcontextprotocol.io/run/legacy-clients/), [SDK autorización](https://py.sdk.modelcontextprotocol.io/run/authorization/). La revisión actual es stateless por solicitud; el SDK se encarga de esa diferencia respecto de la negociación legacy. No se escribió un protocolo casero ni se interpretó REST como MCP.

Alcance pendiente: proxy hacia servidores MCP externos, stdio/HTTP+SSE antiguo, OAuth/discovery, interoperabilidad específica Inspector/IDE/Claude, herramientas externas, sampling/elicitation/subscriptions y mediciones de producción. No confundir la dependencia opentelemetry-api del SDK con instrumentación/exportación propia de AEGIS; OpenTelemetry/SSE de la aplicación sigue pendiente. Docker/CI remotos y Linux/Python 3.12 no se ejecutaron; sí instalación limpia Windows/Python 3.13. No hubo push/publicación/despliegue ni integración pública en el portafolio.

## Próximas fases, sin repetir esta auditoría

### Integración en el portafolio — 11 de diciembre de 2026

El usuario autorizó incorporar AEGIS al repositorio y mostrar su tarjeta. Se añadió
como primer proyecto en `../PORTFOLIO-2-restored/PORTFOLIO-2/index.html`, la base
activa servida por Rastrelia en `http://127.0.0.1:4318/portafolio/#aegis`. Se preservaron
las demás tarjetas y la identidad visual existente. Portada real reutilizada:
`docs/screenshots/aegis-desktop.jpg`, copiada a `img/aegis-real.jpg`, sin recortes ni
imágenes generadas. Ficha: políticas/gateway REST y MCP, aprobaciones, replay,
comparación sin efectos, evidencia HMAC, pruebas y límites reales. No afirma aptitud
para producción, IA generativa ni envíos de correo reales.

Acceso a aplicación local visible solo en host loopback; la autenticación continúa
igual y nunca se incrustan tokens. En otros hosts solo se ofrece código/documentación.
No se creó una sesión pública anónima ni se desplegó el backend.

GitHub CLI funciona fuera del aislamiento de red. Verificación remota descubrió
GitHub Pages activo desde `main` y raíz del repositorio C4045/Mi-Portafolio. Por eso
se usa rama `codex/aegis-portfolio` y PR, sin fusionar ni activar publicación del sitio.
La copia limpia `.delivery-aegis/` separa esta entrega de las modificaciones previas
de otros proyectos. Incluye fuente de AEGIS en `proyectos/AEGIS`, sin `var`, claves,
SQL privados, logs, entornos ni cachés. El original `aegis/` sigue siendo el directorio
de desarrollo. CI raíz acotado al proyecto; workflow interno conservado para futura
separación. No subir cambios pendientes de otros proyectos ni sus eliminaciones.

Esta integración reemplaza la tarea de esperar a incluir AEGIS en el catálogo;
las ampliaciones funcionales siguientes continúan pendientes y documentadas.

Verificación de la entrega: 53 pytest y 10 pruebas Node aprobadas desde la copia
empaquetada, Ruff/formato y sintaxis JS correctos. Tarjeta revisada en navegador
real de escritorio y viewport móvil 390 px: imagen cargada (1425 px originales),
detalles desplegables operativos, enlace local visible, sin desbordamiento horizontal
ni errores de consola observados. Se versionaron CSS y JS para evitar caché antigua.
Se revisaron los archivos a entregar contra las credenciales locales reales sin
imprimirlas; ninguna aparece. Los directorios privados permanecen ignorados.

Entrega subida: commit `4e17ecb`, rama `codex/aegis-portfolio`, PR en borrador
https://github.com/C4045/Mi-Portafolio/pull/1 . GitHub Actions ejecutó también los
checks en Ubuntu/Python 3.13 y terminó correctamente (run `48798104764`). Esto
valida pruebas y lint en Linux, no equivale a validar Docker ni un despliegue.
`main` no fue modificado, no se fusionó el PR y no se activó una publicación del sitio.
Para continuar: desarrollar en `aegis/`, sincronizar solo fuente permitida hacia
`proyectos/AEGIS` en `.delivery-aegis/` y actualizar la rama; preservar `var/` privado.

1. Completar backend: lifecycle de identidades, roles/permisos individuales, límites HTTP, estados y errores tipados, expiración periódica, listado paginado de artefactos y SSE con autenticación. La lectura individual de artefactos y los eventos paginados por ejecución ya funcionan. Pruebas de límites, cancelaciones y reinicios. PostgreSQL con migraciones cuando se requiera concurrencia multiproceso; conservar SQLite para desarrollo si resulta útil.
2. Backend de replay y comparación completado en esta fase; interfaz conectada en fase 3 y laboratorio defensivo acotado implementado en fase 4. Ampliar cobertura únicamente con pruebas verificables. No afirmar detección semántica universal de prompt injection.
3. MCP Streamable HTTP integrado y probado en fase 5. Pendientes ampliar interoperabilidad de hosts/transportes cuando se solicite y completar OpenTelemetry; checkpoint firmado y anclaje verificable; SDK mínimo después de estabilizar contratos. No crear conectores de red arbitrarios.
4. Interfaz actual implementada en ES modules/HTML/CSS/SVG con ES/EN, grafo real, control humano, replay y comparación. Próximas ampliaciones visuales deben conservar esta identidad y los contratos. No declarar React/TypeScript, SSE ni WebSockets: no están utilizados. Antes de crecer significativamente, reevaluar tipado/bundler sin reescritura automática.
5. Ampliar la demostración completa de 60–90 segundos y pruebas E2E; instalación limpia/Compose/CI; mediciones reproducibles y documentación de límites. La tarjeta con alcance local ya se integró por autorización del usuario. Conservar el diseño y proyectos existentes. Push de la entrega autorizado; fusión a main y despliegue no autorizados.

No declarar AEGIS completo por tener estas fases de backend funcionando. La descripción para CV y la ficha pública deben corresponder a funcionalidades ya comprobadas, no a toda la visión solicitada.
