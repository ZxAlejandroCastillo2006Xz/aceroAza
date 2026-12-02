# Normativas y estándares aplicados

| Norma / estándar | Qué exige (resumen) | Cómo se cumple en el sistema | Evidencia |
|---|---|---|---|
| OWASP Top 10 – A01 Control de acceso | Mínimo privilegio | Roles Operador, Supervisor, Calidad, Administrador con permisos por grupo (`crear_roles`) | `trefilado/tests.py`, `tests_roles.py` |
| OWASP A02/A07 Fallas criptográficas y autenticación | Secretos protegidos, contraseñas seguras, límite de intentos | Tokens de dispositivo guardados solo como hash, bloqueo de login por intentos, `SECRET_KEY` por entorno | `trefilado/seguridad.py` |
| OWASP A03 Inyección | Consultas parametrizadas | ORM de Django, validación del payload de la API | Pruebas de seguridad |
| OWASP A05 Configuración de seguridad | Cabeceras y modo producción | `DEBUG=0`, HSTS, cookies seguras, CSP con *nonce* | `evidencias/02_check_deploy.txt` |
| OWASP A06 Componentes vulnerables | Dependencias revisadas | `pip-audit` sin hallazgos; `bandit` 0 hallazgos | `evidencias/03`, `04` |
| ISO/IEC 27001 (Anexo A: A.5.15, A.8.5, A.8.15, A.8.24) | Control de acceso, autenticación segura, registro y criptografía | Roles, bloqueo de cuentas, auditoría de eventos, TLS a la base con verificación (`verify-full`) | `EventoAuditoria`, `DESPLIEGUE.md` |
| WCAG 2.1 AA | Contraste, foco visible, no depender solo del color, movimiento limitado | Estados con ícono + texto + color, foco visible, `prefers-reduced-motion`, máx. 2 pulsos (2.3.1) | `templates/base.html` |
| Ley 19.628 / 21.719 (Chile, datos personales) | Minimizar y proteger datos | Solo se guarda usuario y acciones laborales; sin datos sensibles | Modelo de datos |
| 3FN (normalización) | Sin redundancia ni dependencias transitivas | 13 tablas propias con claves foráneas e índices | Informe técnico |
