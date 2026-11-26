"""
Configuración central del backend — Dashboard Operativo Inovitz.

TODO lo sensible (Client Secret, futura API key de OpenAI/Anthropic) se lee de
variables de entorno. Nunca se hardcodea aquí ni se sube al repo. En el
servidor real (Debian, con Ángel), estas variables se configuran en el entorno
del servicio (systemd EnvironmentFile, o un .env que NO se versiona).

Los identificadores que NO son secretos (Tenant ID, Client ID, Site ID, Drive
ID) sí se dejan como default aquí, porque son los mismos que ya confirmó TI
por correo (24/25-sep-2026) y no cambian entre entornos.
"""
import os
from dataclasses import dataclass, field
from typing import Optional


def _env(name: str, default: Optional[str] = None, required: bool = False) -> Optional[str]:
    val = os.environ.get(name, default)
    if required and not val:
        raise RuntimeError(
            f"Falta la variable de entorno {name!r}. Revisa el .env del servidor "
            f"(ver backend/.env.example y backend/README.md)."
        )
    return val


@dataclass(frozen=True)
class EntraIDConfig:
    # Identificadores confirmados por TI (Ángel) el 24-sep-2026 — no son secretos.
    tenant_id: str = "37911699-f8ef-469f-977d-2531ee53dc5e"
    client_id: str = "bb3b9002-5f25-42f3-bd50-f10695c3230e"
    redirect_uri: str = "https://dashboard-inovitz.grupocsi.com/auth/callback"
    # Secreto real — SOLO viene de la variable de entorno ENTRA_CLIENT_SECRET.
    # Nunca hardcodeado, nunca en el código fuente ni en este repo.
    client_secret: Optional[str] = field(default_factory=lambda: os.environ.get("ENTRA_CLIENT_SECRET"))

    @property
    def authority(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}"


@dataclass(frozen=True)
class SharePointConfig:
    # Confirmados por TI el 24-sep-2026 (correo de registro de la app).
    site_hostname: str = "buzzwordcom.sharepoint.com"
    site_id: str = "buzzwordcom.sharepoint.com,7c3f96c8-0d38-4f27-b059-e4167e152ed7,375a3a0e-a2f5-4c12-a1c2-41e90c352f64"
    drive_id: str = "b!yJY_fDgNJ0-wWeQWfhUu1w46Wjf1ohJMocJB6Qw1L2QRFnCWV5gnQa0TqT80FfJv"
    # Ruta dentro del drive donde vive la bitácora de Conekta. Cuando se sumen
    # otras campañas, cada una tendrá su propia ruta bajo el mismo sitio/drive
    # (el permiso Sites.Selected ya cubre el sitio completo).
    conekta_excel_path: str = "Dashboard Operaciones Inovitz/2026/CC/Conekta/Bitacora_Conekta_2026.xlsx"


@dataclass(frozen=True)
class AIConfig:
    """
    Selecciona el proveedor de IA generativa real para 'Asistente de Datos' y
    'Diagnóstico automático'. Mientras no haya una API key real configurada,
    el sistema usa el proveedor 'rules' (Fase 1: consulta directa + promedio
    histórico simple, ya validado y honestamente etiquetado en el prototipo).

    provider: "rules" | "openai" | "anthropic"
    """
    provider: str = field(default_factory=lambda: os.environ.get("AI_PROVIDER", "rules"))
    openai_api_key: Optional[str] = field(default_factory=lambda: os.environ.get("OPENAI_API_KEY"))
    anthropic_api_key: Optional[str] = field(default_factory=lambda: os.environ.get("ANTHROPIC_API_KEY"))


@dataclass(frozen=True)
class AppConfig:
    entra: EntraIDConfig = field(default_factory=EntraIDConfig)
    sharepoint: SharePointConfig = field(default_factory=SharePointConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    timezone: str = "America/Mexico_City"  # Confirmado por TI (Ángel), 25-sep-2026: CST, UTC-6, sin horario de verano.
    daily_refresh_hour: int = 11  # 11:00 a.m. hora de oficina, pedido original de Jeremy.
    session_secret: Optional[str] = field(default_factory=lambda: os.environ.get("SESSION_SECRET"))
    # Ronda (25-sep-2026): el archivo HTML del dashboard real (ver app/routers/frontend.py).
    # Por default apunta a la copia que vive DENTRO de backend/ (se sincroniza a mano desde el
    # archivo de trabajo -- ver comentario en app/frontend/dashboard.html), para que viaje junto
    # con el resto del backend al empaquetarse. Configurable por si el despliegue real usa otra ruta.
    frontend_html_path: str = field(
        default_factory=lambda: os.environ.get(
            "FRONTEND_HTML_PATH",
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "dashboard.html"),
        )
    )
    # Ronda (28-sep-2026, pedido de Jeremy): pantalla de entrada que se muestra antes de
    # redirigir a Microsoft -- por default GET "/" mandaba directo a "/auth/login" sin
    # ninguna pantalla propia primero. Página estática, sin datos que inyectar.
    login_html_path: str = field(
        default_factory=lambda: os.environ.get(
            "LOGIN_HTML_PATH",
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "login.html"),
        )
    )
    # Ronda (28-oct-2026): pantalla del agente para registrar su guardia de fin de semana y pantalla de Dirección para administrar esos accesos.
    guardia_html_path: str = field(
        default_factory=lambda: os.environ.get(
            "GUARDIA_HTML_PATH",
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "guardia.html"),
        )
    )
    accesos_html_path: str = field(
        default_factory=lambda: os.environ.get(
            "ACCESOS_HTML_PATH",
            os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "frontend", "accesos-agentes.html"),
        )
    )


config = AppConfig()
