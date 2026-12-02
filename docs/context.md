# Documento de Contexto del Proyecto

> **Fuente de verdad del proyecto.** Este documento debe mantenerse actualizado ante cualquier cambio de requisitos, stack o decisiones de diseño.
>
> Última actualización: 2026-11-19

---

## Estado actual de la implementación

Las secciones 1–5 describen el **contrato objetivo** del proyecto. No hay que confundirlo con lo ya construido:

| Iteración | Alcance | Estado |
|-----------|---------|--------|
| IT1 | Skeleton del proyecto y pipeline CI | Implementada |
| IT2 | Conector Enable Banking (ING) | Implementada |
| IT3 | Writer de Google Sheets | Implementada |
| IT4 | Pipeline ING → Sheets (MVP) | Implementada |
| IT5 | Multi-banco con resiliencia parcial | Implementada |
| IT6 | Notificación de errores por email | Implementada |
| IT7 | Scheduler en GitHub Actions | Implementada (2026-10-17) |
| IT8 | Pasada diaria única, crudo + layout (`banking daily`) | Implementada (2026-11-07) |
| 010 | Diagnóstico de errores de Enable Banking (cuerpo del `422`) | Implementada |
| 011 | Verificación del layout contra el documento real | Implementada (documentación) |
| 012 | Bloqueo de MyInvestor y Sabadell en el login documentado | Implementada (documentación) |
| 017 | Orden de pestañas consistente y campos reales de la transacción | Implementada (2026-11-19) |
| 018 | Origen real de la categoría: qué campo trae valores usables | Implementada (2026-11-19, medición) |
| 019 | Retirar la columna y el sumatorio por categoría | Implementada (2026-11-19) |

Las ocho iteraciones del roadmap están implementadas: el scheduler automático (UC1), el disparo manual vía `workflow_dispatch` (UC2) y la notificación por email ante fallo (UC3) viven ya en el repositorio. La planificación de intención vive en `docs/roadmap.md`; el trabajo posterior a IT8 no se planifica ahí sino en `odd/tasks/`, con una entrada por unidad de trabajo.

IT8 se construyó en dos unidades que el roadmap registra juntas: la pestaña de layout (`specs/008-monthly-sheet-layout/`) y la pasada diaria única que escribe ambas pestañas con un solo recorrido (`specs/016-single-daily-pass/`). Desde entonces el scheduler ejecuta `banking daily`, no `sync`.

Las cabeceras de las specs y esta tabla ya no se contradicen: desde el 2026-11-19 todas las de `specs/002`-`specs/016` dicen «Implementada» / «Implemented», que es el estado real de un trabajo fusionado (`specs/010` sigue sin cabecera porque solo tiene `tasks.md`). El resumen de qué está construido sigue siendo esta tabla, no las specs: cada spec describe el contrato de su iteración, no el estado actual del sistema.

**Observabilidad**
Implementada en `src/banking/logging_config.py`. El entry point de la CLI instala sobre el logger raíz el formato exigido por la constitución (`%(asctime)s %(levelname)s %(name)s: %(message)s`) y resuelve el nivel desde la variable de entorno `LOG_LEVEL` (por defecto `INFO`; un valor no reconocido cae a `INFO`, para que un error de tipeo no aborte una sincronización). Importar `banking` nunca reconfigura el logging de la aplicación anfitriona.

**Despliegue y operación (IT7)**
El scheduler vive en `.github/workflows/sync.yml`, separado del pipeline de CI (`.github/workflows/ci.yml`):

- **Disparadores**: `schedule` con una única entrada `cron: "0 6 * * *"` (06:00 UTC ≈ 08:00 Madrid en verano) y `workflow_dispatch` sin parámetros. Ni `push` ni `pull_request` disparan la sincronización. La hora se cambia editando esa línea del cron, que es el único punto de configuración horaria; los workflows programados solo se ejecutan desde `main`.
- **Ejecución**: job único `ubuntu-latest`, Python 3.12, `timeout-minutes: 10`, `permissions: contents: read` y `concurrency: banking-sync` con `cancel-in-progress: false` (serializa las ejecuciones para que nunca haya dos escrituras simultáneas en la misma pestaña).
- **Sin lógica de CI en el código**: el workflow ejecuta `python -m banking daily`, el mismo comando que en local.
- **Configuración**: los 14 secretos de GitHub se validan como primer paso (fallo en menos de un minuto, nombrando el ausente y sin llamar a ninguna API, para no gastar la cuota PSD2 de 4 peticiones/cuenta/día) y se materializan en los dos mecanismos que usa el código: el `.env` cifrado del `SecretStore` (11 claves, vía `python -m banking secrets set`) y el fichero de firma RSA de Enable Banking (`eb-config.json` + PEM en `$RUNNER_TEMP`, fuera del workspace).
- **Resultado**: el estado de la ejecución coincide con el exit code del proceso (`0`-`4`, ver tabla de notificaciones) y cada ejecución publica un resumen en su página con bancos procesados, movimientos escritos, fallos con su motivo y duración total. Ese resumen ya no se deduce de la prosa del log: el workflow invoca `python -m banking daily --summary-json "$RUNNER_TEMP/banking-summary.json"` y el proceso escribe un documento JSON (`banking.summary/v1`, construido en `src/banking/summary_file.py`) con los conteos por banco, los movimientos de cada pestaña, la duración y la cabecera exacta que imprimió (`headline`). El paso de resumen lee esos campos; si el fichero falta o no es JSON válido (el proceso murió antes de escribirlo), los conteos bajan a `0` y la cabecera a una frase de reserva, nunca un error de shell. Sin el flag, `banking daily` imprime exactamente lo mismo que antes y no escribe ningún fichero: el flag es de presentación, no de negocio. El documento se escribe también en los dos caminos de fallo, con el exit code final (incluido el `4` del aviso no entregado), y un fallo de escritura sólo añade un aviso en `stderr` sin tocar el código de salida.
- **Primera ejecución real de la pasada diaria fusionada**: 2026-11-07, ejecución [`42366404900`](https://github.com/jfcocastellano/personal-banking/actions/runs/42366404900) (`workflow_dispatch` sobre `main` en `0e1f848`) con `success` en 36 s. Resumen publicado: «Pasada diaria completada: 2/4 bancos — 13 movimientos en la pestaña 2026-11 y 13 filas en la pestaña 2026-11 Gastos (8.99s)», con `status=full_success`, `rows_written=13`, `balance_rows=4` y `balances_reported=2`. MyInvestor y Banco Sabadell quedaron sin sesión PSD2, que es estado quieto y no fallo.
- **Retraso del cron**: en las ejecuciones observadas del 2026-11-01 al 2026-11-10 el `cron: "0 6 * * *"` aterrizó entre las 12:10 y las 14:57 UTC (retraso de **6 a 9 h** por la cola de GitHub), sin ninguna corrida perdida. La cuota PSD2 se consume cuando la pasada arranca, no cuando estaba programada, así que dos ejecuciones el mismo día son dos pasadas completas sobre la misma cuota: el 2026-11-09 el dispatch de las 14:54 y el cron de las 14:57 corrieron con tres minutos de diferencia sobre el mismo día UTC.

- **El libro tiene una sola pestaña por mes (tarea 021)**: `2026-11` ya es la pestaña de layout, renombrada el 2026-11-22 desde `2026-11 Gastos`. La cruda `2026-11` que preveía la migración no llegó a existir — el renombrado a mano se había dado por hecho sin aplicarse, y ese fallo silencioso habría creado una pestaña vacía en la siguiente pasada, dejando los bloques manuales (`G:H`, `J:K`) en una pestaña que el proceso ya no escribe. Octubre sigue con el par crudo/layout (`2026-10` y `2026-10 Gastos`) y funciona como archivo: el código no toca ninguna de las dos.
- **El panel derecho son dos tablas y un bloque de saldos (tarea 022)**: `INGRESOS` ocupa `J2:K10` con siete conceptos fijos —`Nómina`, `Acciones IB`, `Dividendos IB`, `Opciones IB`, `Intereses IB`, `MyInvestor`, `Parking`— cuyos importes teclea el dueño en `K4:K10`; `RESUMEN MES` ocupa `J12:K17` y contiene `Ingresos totales` (`=SUM(K4:K10)`), `Gastos míos` (`=-SUM($E$4:$E$403)`, el neto de la columna de importes cambiado de signo —la columna viene firmada del banco, así que un Bizum recibido resta—, en positivo y restado), `Gastos comunes` (`=H53`, el total `H` del bloque manual) y `Total` (`=K14-K15-K16`), con el `Total` pegado a `Gastos comunes` (el dueño hizo quitar la fila en blanco que los separaba); `SALDO CUENTAS` empieza en `J19`, con cabecera `CUENTA`/`CANTIDAD`, y su `TOTAL` cierra el panel en la fila 29 como muy tarde. Cada bloque va con una banda de título oscura y letras blancas encima de una banda de cabecera más clara, copiadas de la captura del dueño: `INGRESOS` verde (`9BBB59` sobre `92D050`), `RESUMEN MES` azul (`4F81BD` sobre `548DD4`) y `SALDO CUENTAS` rojo teja (`C0504D` sobre `FABF8F`). El contenido de las tres tablas lee desde el borde izquierdo —los conceptos y las cabeceras `CONCEPTO`/`CANTIDAD`—, los importes de `K` siguen centrados y los títulos de banda van centrados sobre `J:K`. Todas las filas de la pestaña van a 28 px —títulos, cabeceras y cuerpo, desde una fila de gasto que el dueño señaló como referencia— y el ancho de cada columna de contenido se calcula en la pasada diaria a partir del mayor valor de la pestaña más un margen, con suelos para las columnas de importe y techo de 400 px para una descripción de transferencia larga. En `G:H` el catálogo es de dos niveles: los encabezados de sección (`Alimentación`, `Gatos`, `Piso`, `Streaming`, `Transporte`…) van al ras y sus líneas (`Mercadona`, `Gasolina día`…) van tabuladas con 24 pt de sangría, como en el libro de referencia, y los `Día` un escalón más adentro (48 pt). Ninguna fórmula del layout lleva separador de argumentos: la hoja está en `es_ES`, donde Sheets espera `;` y lee la coma como marca decimal, así que el `SUMIF(...,"<0",...)` que traía el resumen se guardaba como fórmula pero se pintaba `#ERROR!`; las sumas de un solo rango no llevan separadores y no dependen del idioma, y un test lo fija (`test_no_formula_depends_on_the_spreadsheet_locale`). La pasada diaria limpia y reescribe `J12:K29`, no `K4:K10`: los ingresos a mano sobreviven a cualquier refresco, igual que los comunes en `G:H`. Una pestaña que aún tenga la geometría vieja (resumen en `J4:K6`, saldos desde `J8`) se reinicia una sola vez desde `J2`, para que los importes viejos del resumen no se confundan con ingresos tecleados. El aspecto no depende de un script suelto ni de la antigüedad de la pestaña: `_apply_style` corre en las dos rutas del escritor —creación y refresco— y manda en un solo `batch_update` los merges de las cinco bandas de título, el alto de fila y el payload puro de `style.py`, así que un mes recién creado nace igual que los viejos y una pestaña que perdió el formato se repinta en la pasada siguiente; `2026-12`, la primera pestaña nacida después de 022, salió plana porque la creación solo ponía títulos en negrita, y se repintó por API el 2026-12-02 sin tocar sus valores. El estilo alcanza a todas las pestañas de layout, no solo al mes en curso: `python -m banking style` (`--sheet NOMBRE`, repetible) repinta en un `batchUpdate` por pestaña las que ya existen sin escribir un solo valor, y las que no son de layout se dejan fuera con su motivo —la rejilla cruda de octubre, que conserva las cinco columnas del pipeline viejo—; el comando es idempotente y se puede repetir cuando haga falta. Una pestaña con el panel anterior a 022 no se pinta sino que se rechaza, porque las bandas nuevas caerían sobre otras filas y la dejarían a medias: `2026-10 Gastos` se migró el 2026-12-02 con el mismo camino que usa el refresco (`_write_summary_region`), conservando sus saldos (ING 2.803,40; Revolut 11,22) y arreglando de paso el `#ERROR!` que arrastraba del `SUMIF` con comas.

Los runbooks de alta de secretos, primera ejecución, rotación de credenciales y re-autorización de sesiones PSD2 caducadas están en `specs/007-scheduler-github-actions/quickstart.md` y, en versión operativa, en la sección IT7 de `quickstart.md`. La reconstrucción completa de las 14 credenciales desde cero (clave maestra, `app_id`/PEM de Enable Banking, flujo de consentimiento PSD2, cuenta de servicio de Google, app password de Gmail y subida a GitHub Secrets) está en `docs/credentials-setup.md`.

---

## 1. Visión y Propósito

**Descripción general**
Proceso automatizado que consulta los movimientos bancarios del mes en curso de cuatro entidades financieras (ING, Revolut, MyInvestor y Banco Sabadell) a través de sus APIs, y los consolida en un documento Google Sheets. El objetivo es disponer de un cuadro de control mensual de ingresos y gastos, actualizado automáticamente sin intervención manual.

**Comportamiento central**
Cada mes tiene su propia pestaña en el Google Sheet (ej. `2026-06`). Durante el mes en curso, cada ejecución sobreescribe el contenido de esa pestaña con todos los movimientos desde el día 1 hasta la fecha de ejecución. Al inicio de un nuevo mes, el proceso crea automáticamente la pestaña correspondiente. Las pestañas de meses anteriores no se modifican y actúan como histórico permanente.

**Entidades bancarias en scope (v1)**
ING, Revolut, MyInvestor, Banco Sabadell.

---

## 2. Usuarios y Casos de Uso

**Usuario**
Un único usuario (el propietario del sistema). No hay autenticación, gestión de sesiones ni roles.

**Casos de uso**

| ID  | Caso de uso                | Disparador                        |
|-----|----------------------------|-----------------------------------|
| UC1 | Sincronización programada  | Scheduler automático (GitHub Actions) |
| UC2 | Sincronización manual      | `workflow_dispatch` en GitHub Actions |
| UC3 | Notificación de error      | Fallo en cualquier punto del proceso  |

UC1 y UC2 ejecutan exactamente el mismo proceso. La única diferencia es quién los dispara.

**Gestión de configuración y secretos**
Las credenciales sensibles (credenciales bancarias, tokens, contraseñas) se almacenan **encriptadas**.

- **Producción (GitHub Actions):** GitHub Secrets, encriptados por GitHub.
- **Desarrollo local:** fichero `.env` excluido de control de versiones. Los valores sensibles se almacenan encriptados con AES-256 (librería `cryptography`). La clave maestra de desencriptación se almacena como variable de entorno real del sistema operativo, nunca dentro del fichero `.env`.

**Notificaciones**
En caso de error, el sistema envía **un único email agregado** al propietario con el detalle del fallo: los bancos que fallaron con su motivo y los que sí se sincronizaron. No hay notificación en caso de éxito.

El email se envía mediante Gmail SMTP (`smtplib` de la stdlib, sin dependencias nuevas) dentro del flujo de `python -m banking daily` y del de `python -m banking sync`, antes de devolver el código de salida. La configuración son cinco claves del `SecretStore`: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` (contraseña de aplicación de Gmail) y `NOTIFY_EMAIL_TO`. Si falta cualquiera de ellas, la notificación se omite con un `WARNING` y el código de salida del desenlace no cambia. Las reglas de envío son las mismas para los dos comandos: correo en fallo parcial, fallo total y fallo de escritura en Sheets; nunca en éxito completo ni cuando todos los bancos están sin sesión PSD2.

**Comandos**

| Comando | Qué escribe | Argumentos |
|---|---|---|
| `python -m banking daily` | la pestaña del mes en curso (`YYYY-MM`, formato de layout) en una sola pasada; desde la tarea 021 ya no se escribe la pestaña cruda | ninguno de negocio: el mes es siempre el de ejecución. `--summary-json PATH` es una opción de presentación que escribe el resumen de la corrida en JSON |
| `python -m banking sync` (heredado, ver tarea 022) | solo la pestaña cruda `YYYY-MM` | ninguno |
| `python -m banking layout` | solo la pestaña `YYYY-MM` | `--month YYYY-MM` opcional |

`banking daily` es la pasada diaria única (feature 016) y es lo que corre el scheduler de IT7 desde entonces: un solo proceso que consulta cada banco **una vez** para movimientos y **una vez** para saldo, y escribe la pestaña del mes con ese mismo conjunto de movimientos. Esa es la decisión de arquitectura: no se encadenan `sync` y `layout`, porque entre los dos harían 5 GET por cuenta (2 de `sync` y 3 de `layout`) y leerían los movimientos dos veces; la pasada diaria hace 2 llamadas de datos y **una sola** consulta de sesión, es decir 3 GET por cuenta más paginación. El margen frente al límite PSD2 de 4 peticiones por cuenta y día es de **contabilidad, no medido**: 3 GET dejan 1 de margen para una página extra de movimientos si la consulta de sesión cuenta contra el límite, y 2 si no cuenta. El 2026-11-09 corrieron dos pasadas completas en el mismo día UTC —el dispatch de las 14:54 y el cron que llegó a las 14:57—, 6 GET brutos por cuenta, y **las dos terminaron en `success`**. Si la sesión no cuenta contra el límite, esas dos pasadas fueron 4 peticiones de datos por cuenta: exactamente el techo declarado. El dato no distingue «el límite no se aplica» de «se aplicó justo en el techo», así que el margen de 1 GET sigue siendo una hipótesis de contabilidad y no una pared comprobada. `sync` y `layout` siguen existiendo y no cambian de contrato: `sync` queda como corrida cruda suelta y `layout --month` como el camino de backfill de un mes concreto (ambos se benefician del mismo cacheo de sesión: 2 y 3 GET respectivamente).

Códigos de salida de `banking sync` y de `banking daily` (son idénticos):

| Código | Significado |
|---|---|
| `0` | Ningún banco falló y la hoja quedó escrita (sin email). Incluye los bancos sin sesión PSD2, que se reportan aparte y no cuentan como fallo, y la corrida en la que ninguno tiene sesión, que no escribe nada (`Sincronización omitida` / `Pasada diaria omitida`) |
| `1` | Ningún banco que tenía que sincronizar lo logró — nada escrito; email enviado u omitido |
| `2` | ≥1 banco exitoso pero falló la escritura en Google Sheets (en `daily` el mensaje nombra la etapa: `raw` o `layout`); email enviado u omitido |
| `3` | ≥1 banco exitoso y ≥1 fallo **real**, escritura correcta; email enviado u omitido |
| `4` | **Fallo de entrega del email** (el resumen de la ejecución ya se imprimió) |

`banking layout` **no** comparte esa tabla: tiene la suya, más corta y con otro significado, porque es una herramienta manual de backfill y no un proceso de sincronización.

Códigos de salida de `banking layout`:

| Código | Significado |
|---|---|
| `0` | Pestaña de layout escrita |
| `1` | No se pudo escribir la pestaña (credenciales, permisos, cuota o más de 400 movimientos en el mes) |
| `2` | `--month` inválido |
| `3` | Ningún banco pudo leer movimientos: no se escribió nada, para no vaciar un mes existente |

En los dos comandos un fallo de saldo **no** cambia el código de salida: se informa en la línea del banco y la fila de saldo de ese banco queda sin dato. Lo que decide el código es el resultado de los movimientos.

---

## 3. Constraints Duros

**Ejecución**
- Frecuencia: una vez al día mediante GitHub Actions scheduled workflow.
- Soporte para disparo manual vía `workflow_dispatch` en GitHub Actions.
- El retardo ocasional de hasta ~15 min en workflows programados de GitHub es aceptable.

**Infraestructura**
GitHub Actions (free tier). Las credenciales sensibles se almacenan como GitHub Secrets. No se requiere servidor propio ni hardware adicional.

**Persistencia**
Sin base de datos. Google Sheets es el único almacén de datos.

**Resiliencia**
Si una API bancaria falla, el proceso continúa con las entidades restantes y notifica el fallo parcial por email. No se aborta la ejecución completa. Un banco que todavía no tiene sesión PSD2 se reporta aparte (`SIN SESIÓN PSD2`) y no cuenta como fallo: no hay email ni exit `3` por su causa.

---

## 4. Stack Técnico

**Lenguaje y runtime**
Python 3.12+

**Ejecución e infraestructura**
GitHub Actions. El scheduling lo gestiona el workflow YAML (`schedule: cron`). El disparo manual se expone mediante `workflow_dispatch`. No se necesita librería de scheduling en el código.

**APIs bancarias**
Enable Banking como agregador PSD2. Actúa de intermediario entre el proceso y las entidades (ING, Revolut, MyInvestor), abstrayendo las diferencias entre sus APIs individuales.

> ⚠️ **Riesgos a validar antes de implementar:**
> - Confirmar que Enable Banking soporta las cuatro entidades, especialmente MyInvestor (entidad española de menor tamaño, no garantizado en agregadores PSD2). Banco Sabadell es una entidad grande y su soporte PSD2 vía Enable Banking se da por probable, pero debe verificarse con `GET /aspsps` antes de implementar su conector (mismo patrón que la verificación ya hecha para ING).
> - Las sesiones PSD2 expiran cada 90-180 días y requieren re-autorización manual (flujo browser); no hay refresh automático.
> - El rate limit PSD2 declarado es de 4 peticiones/cuenta/día y una pasada diaria gasta 3 GET, así que por esa contabilidad no hay margen para una segunda pasada. El 2026-11-09 una segunda pasada en el mismo día funcionó igual (ver el margen de la pasada diaria), así que dónde está la pared real sigue sin medirse.

**Enable Banking — detalles técnicos**

| Aspecto | Detalle |
|---------|---------|
| Autenticación | JWT firmado con clave RSA privada (RS256; verificado contra API real 2026-08-09) |
| Flujo de consentimiento | OAuth2/PSD2 browser-based, una sola vez; obtiene `session_id` válido 90-180 días |
| Ciclo de vida de sesión | `session_id` con validez 90-180 días; no existen refresh tokens — al expirar requiere re-autorización manual |
| Límite de tasa PSD2 | Máximo 4 peticiones de información de cuenta por día por cuenta (regulación europea). Es lo que declara la norma; cuánto aplica Enable Banking en la práctica no está medido (ver el margen de la pasada diaria) |
| Filtrado de transacciones | Solo sincronizar `status: BOOK`; ignorar `PDNG` (pendientes) e `INFO` (informativas) |
| Sentido del movimiento | `DBIT` = cargo/gasto; `CRDT` = abono/ingreso |
| Paginación | Parámetro `continuation_key` en el endpoint de transacciones |
| Config local | `~/.config/banca-personal/eb-config.json` (`app_id` + ruta a clave RSA). Los `session_id` (uno por banco) y el resto de secretos se leen del `SecretStore` cifrado, respaldado por el fichero `.env` |

**Campos de transacción disponibles**

El objeto `Transaction` de Enable Banking exige `transaction_amount`,
`credit_debit_indicator` y `status`. Todo lo demás es **opcional**: el banco
decide si lo manda, y puede no mandarlo nunca.

| Campo | Tipo | Uso para agrupar |
|-------|------|------------------|
| `merchant_category_code` | string | Categoría ISO 18245 del comercio. Lo más parecido a una etiqueta nativa. |
| `bank_transaction_code` | `{description, code, sub_code}` | Categorización propia de la entidad, p. ej. `Utlandsbetalning / 12 / 32`. |
| `entry_reference` | string | Único **e inmutable** por cuenta; permite reconocer el mismo movimiento entre sesiones PSU. |
| `creditor` / `debtor` | `PartyIdentification` | Nombre de la contraparte. |
| `value_date`, `transaction_date` | date | Fechas más finas que `booking_date`. |
| `balance_after_transaction` | `AmountType` | Saldo corriente por movimiento. |
| `note`, `reference_number`, `reference_number_schema`, `exchange_rate` | varios | Detalle accesorio. |
| `transaction_id` | string | **Inservible como id**: la referencia dice que no identifica la transacción de forma única y que puede cambiar. |

Hoy el conector normaliza `booking_date`,
`transaction_amount.{amount,currency}`, `credit_debit_indicator`,
`remittance_information` y `merchant_category_code`; el resto se descarta en
silencio, porque `Transaction` no tiene dónde guardarlo.

**Medición de población, cerrada el 2026-11-19: el campo llega vacío.** Que la
API documente un campo no significa que ING España o Revolut lo manden. Cada
`fetch_transactions` registra una línea `INFO` con el banco, los registros
vistos, los **nombres** de campo y el agregado de la categoría
(`mcc_populated=N/M`, `mcc_codes=…`). Deliberadamente no hay valores de
importes, fechas, `remittance_information` ni contrapartes: el log de Actions
no es sitio para PII.

En las corridas observadas del 2026-11-12 al 2026-11-18 el resultado es
invariable: ING España `0/29`, `0/35`, `0/39`, `0/41`; Revolut `0/3`, `0/7`,
`0/9`, `0/9`. El nombre del campo llega siempre —los 23 campos del objeto
aparecen como claves— pero `merchant_category_code` viene ausente o vacío en
el **100 %** de los registros de ambos bancos.

Los dos campos nativos quedaron descartados el 2026-11-19 (corrida
[`44495369182`](https://github.com/jfcocastellano/personal-banking/actions/runs/44495369182),
44 movimientos de ING España y 9 de Revolut):

| Campo | ING España | Revolut |
|-------|-----------|---------|
| `merchant_category_code` | `0/44`: la clave llega, el valor no | `0/9`: ídem |
| `bank_transaction_code` | `44/44` poblado, pero `description` vale `Banca online` para **todos** los movimientos, y `code`/`sub_code` vienen vacíos | `9/9` poblado, sin `description`; `code` solo toma `ATM`, `CARD_PAYMENT` y `TOPUP` |

Los dos campos traen algo; ninguno trae una **categoría de comercio**. ING manda la
misma etiqueta de canal para el mes entero (44 de 44 movimientos con `Banca online`) y
Revolut manda el tipo de operación, no lo que se compró. Conclusión: Enable Banking,
tal como lo exponen estas dos entidades, **no ofrece la categoría**. Una nota de
dominio: la etiqueta que la app de ING muestra («Billetes de viaje») es su capa de
producto, alimentada por el MCC del esquema de tarjetas; PSD2 solo obliga a tres
campos y deja el resto al banco, y la pasarela AIS de ING no publica su
enriquecimiento.

**La presentación por categoría se retiró el 2026-11-19.** Con el campo vacío, la
columna `Categoría` de la pestaña cruda estaba en blanco en todas las filas y la
pestaña de gastos colapsaba el mes en una única fila `SIN CATEGORÍA`: se mostraba
una categoría que no existía. La columna, el bloque de sumatorios y
`src/banking/categories.py` se eliminaron; la pestaña de gastos vuelve a listar los
movimientos y a sumar con `SUMIF` sobre su columna de importes. El sondeo de
`merchant_category_code` y `bank_transaction_code` se queda en el log, que es donde
sirve: documenta por qué el dato no está. Las alternativas automáticas —tabla de
reglas sobre el texto del movimiento o sobre la contraparte— quedan sin decidir.

Mientras no haya una categoría con valores, la categorización manual de `G:H`
en la pestaña de gastos se mantiene tal cual: no hay base para reemplazarla.

**Google Sheets**
Autenticación mediante cuenta de servicio de Google Cloud (service account). El JSON de credenciales se almacena como GitHub Secret. El Sheet se comparte con el email de la cuenta de servicio. No requiere intervención humana en ninguna ejecución.

**Notificaciones**
Gmail SMTP con contraseña de aplicación (requiere 2FA activo en la cuenta Google). Usando `smtplib` y `email.message` de la librería estándar de Python — cero dependencias de terceros. Envío sobre `SMTP_SSL` (TLS implícito) con un timeout de 30 s.

**Librerías principales**

| Librería         | Propósito                                          |
|------------------|----------------------------------------------------|
| `gspread`        | Integración con Google Sheets, incluida la autenticación con cuenta de servicio vía `service_account_from_dict()` (`google-auth` se usa transitivamente, no se importa directamente — IT3) |
| `httpx`          | Cliente HTTP para Enable Banking API               |
| `cryptography`   | Encriptación AES-256 de secretos locales y firma JWT RSA (RS256, Enable Banking) |
| `PyJWT`          | Generación y serialización de tokens JWT para autenticación Enable Banking (RS256) |
| `pytest`         | Framework de tests                                 |
| `pytest-mock`    | Mocking en tests                                   |
| `ruff`           | Linting y formateo                                 |
| `mypy`           | Type checking estático                             |
| `pip-audit`      | Auditoría de vulnerabilidades en dependencias (gate de CI) |

> El fichero `.env` lo parsea y escribe el propio `SecretStore` (`src/banking/config/secret_store.py`) con la librería estándar: el proyecto **no** usa `python-dotenv`.

**Dependencias de infraestructura externa**
Enable Banking (cuenta y API key necesarias), Google Cloud (proyecto con Sheets API habilitada, service account), cuenta Gmail con 2FA.

---

## 5. Definition of Done

Una feature se considera terminada cuando se cumplen **todos** los siguientes criterios:

**Tests**
- Tests unitarios e integración implementados con `pytest`.
- Las APIs externas (Enable Banking, Google Sheets, Gmail) se mockean en los tests. No se realizan llamadas reales en el pipeline de CI.
- Sin requisito de cobertura numérico. Se cubren las rutas críticas del flujo principal y los casos de error definidos.

**CI verde en GitHub Actions**
El pipeline de GitHub Actions pasa completamente antes de considerar la feature terminada. El pipeline incluye: tests + linting + formateo + type checking.

**Calidad de código**

| Herramienta | Propósito                                           |
|-------------|-----------------------------------------------------|
| `ruff`      | Linting y formateo (reemplaza flake8 + black + isort) |
| `mypy`      | Type checking estático                              |

Cualquier violación de `ruff` o `mypy` rompe el pipeline de CI./
